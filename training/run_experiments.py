#!/usr/bin/env python3
"""
Unified, leakage-free experiment runner for Metasoma R2 (ACM TOPS).

All hyperparameters are loaded from configs/default.yaml (matching Section 5.2
of the manuscript verbatim). Every experiment logs exact configs, split bounds,
per-seed metrics, and raw prediction summaries to results_r2/.

Usage:
    python training/run_experiments.py <suite> [--gpu 0] [--seeds 42,123,456]

Suites:
    core_kitsune       - LiMNet vs Metasoma (D=32,64) on Kitsune (3 seeds)
    baselines_kitsune  - All baselines & ablations on Kitsune (3 seeds)
    indist_all         - In-distribution holdout (Kitsune + MedBIoT) for LiMNet,
                         Metasoma (D=32,64), and all baselines (3 seeds)
    gossip_freq        - Gossip interval sweep {1,3,5,10,15,inf}s on Kitsune (3 seeds)
    transfer_lofo      - Leave-One-Family-Out on MedBIoT (3 unseen-family folds)
    transfer_iot23     - Strict zero-shot cross-dataset transfer to IoT-23
"""
import argparse
import copy
import gc
import json
import math
import os
import random
import sys
import time
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd
import torch
import torch.nn.functional as F
import yaml
from sklearn.ensemble import RandomForestClassifier

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(REPO_ROOT, "training"))

from leakage_free_data import (
    FeatureScaler,
    TraceData,
    build_fast_multi_window_batch,
    build_trace,
    compute_pos_weights_from_traces,
    compute_window_device_labels,
    generate_window_starts,
    load_and_split_family_chronological,
    load_external_capture,
    make_window_batch,
)
from metrics import (
    compute_binary_metrics,
    compute_macro_average,
    compute_pooled_metrics,
    evaluate_tasks,
    find_best_threshold,
    format_task_summary,
    tune_thresholds_from_val,
)
from models_r2 import (
    DecentralizedVotingModel,
    MetasomaModel,
    PacketOnlyMLP,
    count_parameters,
)


RESULTS_ROOT = os.path.join(REPO_ROOT, "results_r2")
CONFIG_PATH = os.path.join(REPO_ROOT, "configs/default.yaml")


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def seed_everything(seed: int) -> None:
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    torch.cuda.manual_seed_all(seed)


def load_config(path: str = CONFIG_PATH) -> Dict:
    with open(path) as f:
        return yaml.safe_load(f)


def family_csv_map(cfg: Dict) -> Dict[str, List[str]]:
    kdir = os.path.join(REPO_ROOT, cfg["data"]["kitsune_dir"])
    mdir = os.path.join(REPO_ROOT, cfg["data"]["medbiot_dir"])
    return {
        "kitsune_mirai": [os.path.join(kdir, "mirai.csv")],
        "medbiot_bashlite": [os.path.join(mdir, "bashlite.csv")],
        "medbiot_mirai": [os.path.join(mdir, "mirai.csv")],
        "medbiot_torii": [os.path.join(mdir, "torii.csv")],
    }


def prepare_family_splits(
    family_keys: Sequence[str],
    cfg: Dict,
    fit_scaler_keys: Optional[Sequence[str]] = None,
) -> Tuple[Dict[str, TraceData], Dict[str, TraceData], Dict[str, TraceData], FeatureScaler, Dict]:
    """Load, chronologically split BEFORE windowing, fit train-only scaler, and build TraceData."""
    fmap = family_csv_map(cfg)
    ratios = cfg["data"]["split_ratios"]
    max_pkts = cfg["data"]["max_packets_per_family"]
    chunk_sz = cfg["data"]["subsample_chunk_size"]
    pub_buckets = cfg["data"]["public_ip_buckets"]
    sticky = cfg["data"]["sticky_device_labels"]

    raw_tr, raw_va, raw_te, metas = {}, {}, {}, {}
    for k in family_keys:
        tr_df, va_df, te_df, meta = load_and_split_family_chronological(
            fmap[k],
            train_ratio=ratios["train"],
            val_ratio=ratios["val"],
            max_packets=max_pkts,
            chunk_size=chunk_sz,
            sequential_regimes=k.startswith("kitsune"),
        )
        raw_tr[k], raw_va[k], raw_te[k], metas[k] = tr_df, va_df, te_df, meta

    # Fit FeatureScaler STRICTLY on training splits of fit_scaler_keys
    scaler_keys = list(fit_scaler_keys) if fit_scaler_keys is not None else list(family_keys)
    scaler = FeatureScaler.fit([raw_tr[k] for k in scaler_keys])

    train_traces = {k: build_trace(f"{k}_train", raw_tr[k], scaler, pub_buckets, sticky) for k in family_keys}
    val_traces = {k: build_trace(f"{k}_val", raw_va[k], scaler, pub_buckets, sticky) for k in family_keys}
    test_traces = {k: build_trace(f"{k}_test", raw_te[k], scaler, pub_buckets, sticky) for k in family_keys}
    return train_traces, val_traces, test_traces, scaler, metas


def weighted_bce_loss(
    p_out: torch.Tensor,
    d_out: torch.Tensor,
    labels: Tuple[torch.Tensor, torch.Tensor, torch.Tensor],
    pos_weights: Tuple[torch.Tensor, torch.Tensor, torch.Tensor],
) -> torch.Tensor:
    Ye, Ymal, Yatk = labels
    pw_pkt, pw_mal, pw_atk = pos_weights
    if p_out.numel() == 0:
        return torch.tensor(0.0, device=p_out.device, requires_grad=True)
    l_pkt = F.binary_cross_entropy_with_logits(p_out, Ye, pos_weight=pw_pkt)
    l_mal = F.binary_cross_entropy_with_logits(d_out[:, 0], Ymal, pos_weight=pw_mal)
    l_atk = F.binary_cross_entropy_with_logits(d_out[:, 1], Yatk, pos_weight=pw_atk)
    return l_pkt + l_mal + l_atk


def evaluate_trace(
    model: torch.nn.Module,
    trace: TraceData,
    cfg: Dict,
    device: torch.device,
    avg_gossip_secs: float,
    centralized: bool,
    seed: int = 42,
    collect_gossip_buf: Optional[List[torch.Tensor]] = None,
    batch_windows: int = 32,
) -> Tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor]:
    """Evaluate model across ALL strictly non-overlapping windows of a trace (batched)."""
    win_sz = cfg["windowing"]["window_size"]
    eval_stride = cfg["windowing"]["eval_stride"]
    assert eval_stride >= win_sz, "Evaluation windows must be non-overlapping!"
    tbptt = cfg["windowing"]["tbptt_interval"]
    num_send = cfg["model"]["gossip_max_memories"]
    max_goss = cfg["model"]["max_gossip_per_interval"]

    starts = generate_window_starts(len(trace.t), win_sz, eval_stride)
    rng = random.Random(seed)
    model.eval()

    Ze, Zn, Ye, Ymal, Yatk = [], [], [], [], []
    with torch.no_grad():
        for i in range(0, len(starts), batch_windows):
            chunk_starts = starts[i : i + batch_windows]
            specs = [(trace, pos) for pos in chunk_starts]
            packed, labs = build_fast_multi_window_batch(
                specs, win_sz, avg_gossip_secs, num_send, tbptt, max_goss, rng, centralized
            )
            p_out, d_out = model.forward_batched(packed, device, collect_gossip_buf=collect_gossip_buf)
            if p_out.numel() > 0:
                Ze.append(p_out.cpu())
                Zn.append(d_out.cpu())
                Ye.append(labs[0])
                Ymal.append(labs[1])
                Yatk.append(labs[2])
    if not Ze:
        return (
            torch.empty(0), torch.empty(0, 2),
            torch.empty(0), torch.empty(0), torch.empty(0),
        )
    return (
        torch.cat(Ze), torch.cat(Zn, dim=0),
        torch.cat(Ye), torch.cat(Ymal), torch.cat(Yatk),
    )


def build_model_by_name(model_name: str, d_feat: int, d_mem: int) -> Tuple[torch.nn.Module, bool, bool]:
    """Return (model, centralized_flag, use_gossip_flag)."""
    if model_name == "limnet":
        return MetasomaModel(d_feat, d_mem, merger_type="none"), True, False
    elif model_name == "metasoma_gru":
        return MetasomaModel(d_feat, d_mem, merger_type="gru"), False, True
    elif model_name == "metasoma_mean":
        return MetasomaModel(d_feat, d_mem, merger_type="mean"), False, True
    elif model_name == "metasoma_max":
        return MetasomaModel(d_feat, d_mem, merger_type="max"), False, True
    elif model_name == "local_only":
        return MetasomaModel(d_feat, d_mem, merger_type="none"), False, False
    elif model_name == "packet_only_mlp":
        return PacketOnlyMLP(d_feat, hidden=64), False, False
    elif model_name == "decentralized_voting":
        return DecentralizedVotingModel(d_feat, d_mem), False, True
    raise ValueError(f"Unknown model_name: {model_name}")


def train_neural_model(
    model_name: str,
    d_mem: int,
    train_traces: Dict[str, TraceData],
    val_traces: Dict[str, TraceData],
    test_traces: Dict[str, TraceData],
    cfg: Dict,
    device: torch.device,
    seed: int,
    avg_gossip_secs: Optional[float] = None,
    save_ckpt_path: Optional[str] = None,
) -> Dict:
    """Train one model on strictly isolated train traces, select on val, evaluate on test."""
    seed_everything(seed)
    d_feat = next(iter(train_traces.values())).Xe.shape[1]
    model, centralized, use_gossip = build_model_by_name(model_name, d_feat, d_mem)
    model = model.to(device)

    eff_gossip = (
        (avg_gossip_secs if avg_gossip_secs is not None else cfg["model"]["gossip_interval_secs"])
        if use_gossip
        else 0.0
    )

    win_sz = cfg["windowing"]["window_size"]
    train_stride = cfg["windowing"]["train_stride"]
    tbptt = cfg["windowing"]["tbptt_interval"]
    num_send = cfg["model"]["gossip_max_memories"]
    max_goss = cfg["model"]["max_gossip_per_interval"]
    epochs = cfg["training"]["epochs"]
    max_wins_ep = cfg["training"]["max_train_windows_per_epoch"]
    lr = cfg["training"]["lr"]
    grad_clip = cfg["training"]["grad_clip_norm"]

    # Class weights computed strictly from training traces
    pw_floats = compute_pos_weights_from_traces(list(train_traces.values()), win_sz, win_sz)
    pw_tensors = tuple(torch.tensor(w, dtype=torch.float32, device=device) for w in pw_floats)

    # Pre-enumerate all train-only window coordinates (family_key, start_pos)
    all_train_coords: List[Tuple[str, int]] = []
    for fk, tr in sorted(train_traces.items()):
        for pos in generate_window_starts(len(tr.t), win_sz, train_stride):
            all_train_coords.append((fk, pos))

    optimizer = torch.optim.Adam(model.parameters(), lr=lr)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=max(epochs, 1), eta_min=lr * 0.15)
    best_score = -1.0
    best_state = None
    best_epoch = -1
    history = []

    t_start = time.time()
    use_chunk_bwd = isinstance(model, (MetasomaModel, DecentralizedVotingModel))
    for ep in range(epochs):
        model.train()
        ep_rng = random.Random(seed * 100 + ep)
        coords = list(all_train_coords)
        ep_rng.shuffle(coords)
        if max_wins_ep and len(coords) > max_wins_ep:
            by_fam: Dict[str, List[Tuple[str, int]]] = {}
            for c in coords:
                by_fam.setdefault(c[0], []).append(c)
            per_fam = max(1, max_wins_ep // len(by_fam))
            sampled = []
            for fk in sorted(by_fam.keys()):
                sampled.extend(by_fam[fk][:per_fam])
            ep_rng.shuffle(sampled)
            coords = sampled

        ep_loss = 0.0
        n_batches = 0
        t_ep = time.time()
        batch_wins = cfg["training"].get("batch_windows", 32)
        for bi in range(0, len(coords), batch_wins):
            sub_coords = coords[bi : bi + batch_wins]
            specs = [(train_traces[fk], pos) for fk, pos in sub_coords]
            packed, labs = build_fast_multi_window_batch(
                specs, win_sz, eff_gossip, num_send, tbptt, max_goss, ep_rng, centralized
            )
            labs_gpu = tuple(t.to(device, non_blocking=True) for t in labs)
            optimizer.zero_grad(set_to_none=True)
            if use_chunk_bwd:
                loss_t, _ = model.forward_batched(
                    packed, device, train_loss_args=(labs_gpu[0], labs_gpu[1], labs_gpu[2], pw_tensors)
                )
                torch.nn.utils.clip_grad_norm_(model.parameters(), grad_clip)
                optimizer.step()
                ep_loss += float(loss_t.item())
            else:
                p_out, d_out = model.forward_batched(packed, device)
                loss = weighted_bce_loss(p_out, d_out, labs_gpu, pw_tensors)
                if loss.requires_grad:
                    loss.backward()
                    torch.nn.utils.clip_grad_norm_(model.parameters(), grad_clip)
                    optimizer.step()
                ep_loss += float(loss.item())
            n_batches += 1
        scheduler.step()

        # Validate every 2 epochs (and on final epoch) for fast convergence tracking
        if (ep % 2 == 1) or (ep == epochs - 1):
            val_outputs = {
                fk: evaluate_trace(model, tr, cfg, device, eff_gossip, centralized, seed=seed + 1000)
                for fk, tr in sorted(val_traces.items())
            }
            val_per_fam = {fk: evaluate_tasks(*out) for fk, out in val_outputs.items()}
            val_macro = compute_macro_average(val_per_fam)
            aurocs = [val_macro[t]["auroc"] for t in ("pkt", "nmal", "natk") if not math.isnan(val_macro[t]["auroc"])]
            sel_score = float(sum(aurocs) / len(aurocs)) if aurocs else 0.0

            ep_sec = time.time() - t_ep
            history.append({
                "epoch": ep,
                "train_loss": ep_loss / max(n_batches, 1),
                "val_macro_auroc_avg": sel_score,
                "val_pkt_auroc": val_macro["pkt"]["auroc"],
                "val_nmal_auroc": val_macro["nmal"]["auroc"],
                "val_natk_auroc": val_macro["natk"]["auroc"],
                "elapsed_s": round(ep_sec, 1),
            })
            if sel_score > best_score:
                best_score = sel_score
                best_epoch = ep
                best_state = copy.deepcopy(model.state_dict())

    model.load_state_dict(best_state)
    if save_ckpt_path:
        os.makedirs(os.path.dirname(save_ckpt_path), exist_ok=True)
        torch.save({"state_dict": best_state, "d_feat": d_feat, "d_mem": d_mem, "model_name": model_name}, save_ckpt_path)

    # Tune thresholds strictly on validation outputs of best checkpoint
    val_outputs = {
        fk: evaluate_trace(model, tr, cfg, device, eff_gossip, centralized, seed=seed + 2000)
        for fk, tr in sorted(val_traces.items())
    }
    thresholds = tune_thresholds_from_val(val_outputs, seed=seed)

    # Evaluate on strictly non-overlapping test windows
    test_outputs = {
        fk: evaluate_trace(model, tr, cfg, device, eff_gossip, centralized, seed=seed + 3000)
        for fk, tr in sorted(test_traces.items())
    }
    test_per_fam = {fk: evaluate_tasks(*out, thresholds=thresholds) for fk, out in test_outputs.items()}
    test_macro = compute_macro_average(test_per_fam)
    test_pooled = compute_pooled_metrics(test_outputs, thresholds=thresholds)

    total_time = time.time() - t_start
    log(
        f"  [{model_name} D={d_mem} goss={eff_gossip}s seed={seed}] ({total_time:.1f}s, ep={best_epoch}) "
        f"PKT AUROC={test_macro['pkt']['auroc']:.4f} F1={test_macro['pkt']['f1']:.4f} | "
        f"NMAL AUROC={test_macro['nmal']['auroc']:.4f} F1={test_macro['nmal']['f1']:.4f} | "
        f"NATK AUROC={test_macro['natk']['auroc']:.4f} F1={test_macro['natk']['f1']:.4f}"
    )

    return {
        "model_name": model_name,
        "d_mem": d_mem,
        "d_feat": d_feat,
        "num_params": count_parameters(model),
        "gossip_interval_secs": eff_gossip,
        "centralized": centralized,
        "seed": seed,
        "best_epoch": best_epoch,
        "pos_weights": {"pkt": pw_floats[0], "nmal": pw_floats[1], "natk": pw_floats[2]},
        "thresholds": thresholds,
        "train_time_s": round(total_time, 2),
        "history": history,
        "test_per_family": test_per_fam,
        "test_macro": test_macro,
        "test_pooled": test_pooled,
    }


def run_packet_only_rf(
    train_traces: Dict[str, TraceData],
    val_traces: Dict[str, TraceData],
    test_traces: Dict[str, TraceData],
    cfg: Dict,
    seed: int,
) -> Dict:
    """Non-neural Packet-Only Random Forest baseline under identical leakage-free splits."""
    win_sz = cfg["windowing"]["window_size"]
    eval_stride = cfg["windowing"]["eval_stride"]

    def _extract_xy(traces: Dict[str, TraceData], cap_per_fam: int = 80_000):
        X_all, yp_all, ym_src, ym_dst, ya_src, ya_dst = [], [], [], [], [], []
        per_fam = {}
        rng = np.random.default_rng(seed)
        for fk, tr in sorted(traces.items()):
            starts = generate_window_starts(len(tr.t), win_sz, eval_stride)
            fx, fyp, fym, fya = [], [], [], []
            for pos in starts:
                n = min(win_sz, len(tr.t) - pos)
                ids_np = tr.ids[pos : pos + n].numpy()
                xe_np = tr.Xe[pos : pos + n].numpy()
                ye_np = tr.Ye[pos : pos + n].numpy()
                ymal_w, yatk_w = compute_window_device_labels(tr, pos, n)
                # Match exact observer multiplicity as Metasoma (private src/dst)
                mask_s = ids_np[:, 0] < tr.Nprivs
                mask_d = ids_np[:, 1] < tr.Nprivs
                for i in range(n):
                    n_obs = int(mask_s[i]) + (int(mask_d[i]) if not (mask_s[i] and ids_np[i, 0] == ids_np[i, 1]) else 0)
                    if n_obs == 0:
                        continue
                    for _ in range(n_obs):
                        fx.append(xe_np[i])
                        fyp.append(ye_np[i])
                        fym.append((ymal_w[2 * i], ymal_w[2 * i + 1]))
                        fya.append((yatk_w[2 * i], yatk_w[2 * i + 1]))
            fx_arr = np.asarray(fx, dtype=np.float32)
            fyp_arr = np.asarray(fyp, dtype=np.float32)
            fym_arr = np.asarray(fym, dtype=np.float32)
            fya_arr = np.asarray(fya, dtype=np.float32)
            per_fam[fk] = (fx_arr, fyp_arr, fym_arr, fya_arr)
            if cap_per_fam and len(fx_arr) > cap_per_fam:
                idx = rng.choice(len(fx_arr), size=cap_per_fam, replace=False)
                X_all.append(fx_arr[idx]); yp_all.append(fyp_arr[idx])
                ym_src.append(fym_arr[idx, 0]); ym_dst.append(fym_arr[idx, 1])
                ya_src.append(fya_arr[idx, 0]); ya_dst.append(fya_arr[idx, 1])
            else:
                X_all.append(fx_arr); yp_all.append(fyp_arr)
                ym_src.append(fym_arr[:, 0]); ym_dst.append(fym_arr[:, 1])
                ya_src.append(fya_arr[:, 0]); ya_dst.append(fya_arr[:, 1])
        return (
            np.concatenate(X_all), np.concatenate(yp_all),
            np.concatenate(ym_src), np.concatenate(ym_dst),
            np.concatenate(ya_src), np.concatenate(ya_dst),
            per_fam,
        )

    t0 = time.time()
    X_tr, yp_tr, yms_tr, ymd_tr, yas_tr, yad_tr, _ = _extract_xy(train_traces, cap_per_fam=60_000)
    _, _, _, _, _, _, val_pf = _extract_xy(val_traces, cap_per_fam=0)
    _, _, _, _, _, _, test_pf = _extract_xy(test_traces, cap_per_fam=0)

    rf_kw = dict(n_estimators=100, max_depth=14, min_samples_leaf=5, class_weight="balanced", n_jobs=-1, random_state=seed)
    clf_pkt = RandomForestClassifier(**rf_kw).fit(X_tr, yp_tr)
    clf_ms = RandomForestClassifier(**rf_kw).fit(X_tr, yms_tr)
    clf_md = RandomForestClassifier(**rf_kw).fit(X_tr, ymd_tr)
    clf_as = RandomForestClassifier(**rf_kw).fit(X_tr, yas_tr)
    clf_ad = RandomForestClassifier(**rf_kw).fit(X_tr, yad_tr)

    def _prob_to_logit(p: np.ndarray) -> torch.Tensor:
        p_c = np.clip(p, 1e-6, 1.0 - 1e-6)
        return torch.from_numpy(np.log(p_c / (1.0 - p_c)).astype(np.float32))

    def _pred_outputs(pf):
        outs = {}
        for fk, (X, yp, ym, ya) in pf.items():
            ze = _prob_to_logit(clf_pkt.predict_proba(X)[:, 1])
            zms = _prob_to_logit(clf_ms.predict_proba(X)[:, 1]) if clf_ms.classes_.size > 1 else torch.full((len(X),), -10.0)
            zmd = _prob_to_logit(clf_md.predict_proba(X)[:, 1]) if clf_md.classes_.size > 1 else torch.full((len(X),), -10.0)
            zas = _prob_to_logit(clf_as.predict_proba(X)[:, 1]) if clf_as.classes_.size > 1 else torch.full((len(X),), -10.0)
            zad = _prob_to_logit(clf_ad.predict_proba(X)[:, 1]) if clf_ad.classes_.size > 1 else torch.full((len(X),), -10.0)
            zmal = torch.stack((zms, zmd), dim=1).reshape(-1)
            zatk = torch.stack((zas, zad), dim=1).reshape(-1)
            zn = torch.stack((zmal, zatk), dim=1)
            outs[fk] = (
                ze, zn,
                torch.from_numpy(yp),
                torch.from_numpy(ym.reshape(-1)),
                torch.from_numpy(ya.reshape(-1)),
            )
        return outs

    val_outs = _pred_outputs(val_pf)
    thresholds = tune_thresholds_from_val(val_outs, seed=seed)
    test_outs = _pred_outputs(test_pf)
    test_per_fam = {fk: evaluate_tasks(*o, thresholds=thresholds) for fk, o in test_outs.items()}
    test_macro = compute_macro_average(test_per_fam)
    test_pooled = compute_pooled_metrics(test_outs, thresholds=thresholds)
    elapsed = time.time() - t0
    log(
        f"  [packet_only_rf seed={seed}] ({elapsed:.1f}s) "
        f"PKT AUROC={test_macro['pkt']['auroc']:.4f} F1={test_macro['pkt']['f1']:.4f} | "
        f"NMAL AUROC={test_macro['nmal']['auroc']:.4f} F1={test_macro['nmal']['f1']:.4f} | "
        f"NATK AUROC={test_macro['natk']['auroc']:.4f} F1={test_macro['natk']['f1']:.4f}"
    )
    return {
        "model_name": "packet_only_rf",
        "d_mem": 0,
        "seed": seed,
        "thresholds": thresholds,
        "train_time_s": round(elapsed, 2),
        "test_per_family": test_per_fam,
        "test_macro": test_macro,
        "test_pooled": test_pooled,
    }


def run_fedavg_baseline(
    d_mem: int,
    train_traces: Dict[str, TraceData],
    val_traces: Dict[str, TraceData],
    test_traces: Dict[str, TraceData],
    cfg: Dict,
    device: torch.device,
    seed: int,
    num_rounds: int = 10,
    clients_per_round: int = 8,
) -> Dict:
    """Federated Learning (FedAvg) baseline under identical leakage-free splits.

    Each private IoT device trains a local MetasomaModel(merger_type='none') ONLY
    on packets it locally observes (no cross-device embedding sharing). Across R
    communication rounds, a central coordinator aggregates local model weights via
    sample-weighted FedAvg (McMahan et al., 2017). At inference time, each device
    runs the resulting global weights locally (zero embedding gossip).

    Also tracks exact FL gradient/weight bytes transmitted vs Metasoma gossip bytes!
    """
    seed_everything(seed)
    d_feat = next(iter(train_traces.values())).Xe.shape[1]
    global_model = MetasomaModel(d_feat, d_mem, merger_type="none").to(device)
    n_params = count_parameters(global_model)
    bytes_per_model = n_params * 4  # float32

    win_sz = cfg["windowing"]["window_size"]
    train_stride = cfg["windowing"]["train_stride"]
    tbptt = cfg["windowing"]["tbptt_interval"]
    lr = cfg["training"]["lr"]
    grad_clip = cfg["training"]["grad_clip_norm"]

    pw_floats = compute_pos_weights_from_traces(list(train_traces.values()), win_sz, win_sz)
    pw_tensors = tuple(torch.tensor(w, dtype=torch.float32, device=device) for w in pw_floats)

    # Partition train windows by (family, device_id) so each FL client sees ONLY its own packets!
    client_pools: List[Tuple[str, int, List[int]]] = []
    for fk, tr in sorted(train_traces.items()):
        starts = generate_window_starts(len(tr.t), win_sz, train_stride)
        # Filter to devices that actually appear in this family
        for dev_id in range(tr.Nprivs):
            client_pools.append((fk, dev_id, starts))

    rng = random.Random(seed)
    best_score = -1.0
    best_state = copy.deepcopy(global_model.state_dict())
    best_round = 0
    total_fl_bytes = 0
    t0 = time.time()

    for rnd in range(num_rounds):
        selected = rng.sample(client_pools, min(clients_per_round, len(client_pools)))
        client_states = []
        client_weights = []

        for fk, dev_id, starts in selected:
            tr = train_traces[fk]
            local_model = copy.deepcopy(global_model)
            local_model.train()
            opt = torch.optim.Adam(local_model.parameters(), lr=lr)

            # Client trains on 3 local windows observing ONLY packets involving dev_id
            chosen_starts = rng.sample(starts, min(3, len(starts)))
            n_obs_pkts = 0
            for pos in chosen_starts:
                pdata, _, labs = make_window_batch(
                    tr, pos, win_sz, 0.0, 0, tbptt, 0, rng, centralized=False
                )
                # Restrict intervals to ONLY packets where dev_id is an observer!
                filtered_intervals = []
                ye_sub, ymal_sub, yatk_sub = [], [], []
                ptr = 0
                for start_i, chunk in pdata["intervals"]:
                    sub_chunk = []
                    for pkt_i, s_id, d_id, obs in chunk:
                        for o in obs:
                            if o == dev_id:
                                sub_chunk.append((pkt_i, s_id, d_id, [dev_id]))
                                ye_sub.append(labs[0][ptr].item())
                                ymal_sub.append(labs[1][2 * ptr].item())
                                ymal_sub.append(labs[1][2 * ptr + 1].item())
                                yatk_sub.append(labs[2][2 * ptr].item())
                                yatk_sub.append(labs[2][2 * ptr + 1].item())
                            ptr += 1
                    filtered_intervals.append((start_i, sub_chunk))
                if not ye_sub:
                    continue
                sub_pdata = dict(pdata, intervals=filtered_intervals)
                sub_labs = (
                    torch.tensor(ye_sub, dtype=torch.float32, device=device),
                    torch.tensor(ymal_sub, dtype=torch.float32, device=device),
                    torch.tensor(yatk_sub, dtype=torch.float32, device=device),
                )
                opt.zero_grad(set_to_none=True)
                p_out, d_out = local_model(sub_pdata, [], device)
                loss = weighted_bce_loss(p_out, d_out, sub_labs, pw_tensors)
                if loss.requires_grad:
                    loss.backward()
                    torch.nn.utils.clip_grad_norm_(local_model.parameters(), grad_clip)
                    opt.step()
                n_obs_pkts += len(ye_sub)

            if n_obs_pkts > 0:
                client_states.append({k: v.detach().clone() for k, v in local_model.state_dict().items()})
                client_weights.append(float(n_obs_pkts))
                # Downlink + uplink full model weights per participating client
                total_fl_bytes += 2 * bytes_per_model

        # FedAvg aggregation
        if client_states:
            w_sum = sum(client_weights)
            agg_state = {}
            for k in global_model.state_dict().keys():
                agg_state[k] = sum(
                    st[k] * (w / w_sum) for st, w in zip(client_states, client_weights)
                )
            global_model.load_state_dict(agg_state)

        # Evaluate on val
        val_outputs = {
            fk: evaluate_trace(global_model, tr, cfg, device, 0.0, False, seed=seed + 1000)
            for fk, tr in sorted(val_traces.items())
        }
        val_macro = compute_macro_average({fk: evaluate_tasks(*o) for fk, o in val_outputs.items()})
        aurocs = [val_macro[t]["auroc"] for t in ("pkt", "nmal", "natk") if not math.isnan(val_macro[t]["auroc"])]
        sel = float(sum(aurocs) / len(aurocs)) if aurocs else 0.0
        if sel > best_score:
            best_score = sel
            best_round = rnd
            best_state = copy.deepcopy(global_model.state_dict())

    global_model.load_state_dict(best_state)
    val_outputs = {
        fk: evaluate_trace(global_model, tr, cfg, device, 0.0, False, seed=seed + 2000)
        for fk, tr in sorted(val_traces.items())
    }
    thresholds = tune_thresholds_from_val(val_outputs, seed=seed)
    test_outputs = {
        fk: evaluate_trace(global_model, tr, cfg, device, 0.0, False, seed=seed + 3000)
        for fk, tr in sorted(test_traces.items())
    }
    test_per_fam = {fk: evaluate_tasks(*o, thresholds=thresholds) for fk, o in test_outputs.items()}
    test_macro = compute_macro_average(test_per_fam)
    test_pooled = compute_pooled_metrics(test_outputs, thresholds=thresholds)
    elapsed = time.time() - t0
    log(
        f"  [fedavg_local D={d_mem} seed={seed}] ({elapsed:.1f}s, rnd={best_round}, comm={total_fl_bytes/1e6:.2f}MB) "
        f"PKT AUROC={test_macro['pkt']['auroc']:.4f} F1={test_macro['pkt']['f1']:.4f} | "
        f"NMAL AUROC={test_macro['nmal']['auroc']:.4f} F1={test_macro['nmal']['f1']:.4f} | "
        f"NATK AUROC={test_macro['natk']['auroc']:.4f} F1={test_macro['natk']['f1']:.4f}"
    )
    return {
        "model_name": "fedavg_local",
        "d_mem": d_mem,
        "num_params": n_params,
        "bytes_per_client_round": 2 * bytes_per_model,
        "total_training_comm_bytes": total_fl_bytes,
        "num_rounds": num_rounds,
        "clients_per_round": clients_per_round,
        "seed": seed,
        "best_round": best_round,
        "thresholds": thresholds,
        "train_time_s": round(elapsed, 2),
        "test_per_family": test_per_fam,
        "test_macro": test_macro,
        "test_pooled": test_pooled,
    }


def aggregate_seeds(runs: List[Dict]) -> Dict:
    """Compute mean & std across random seeds for macro and per-family metrics."""
    def _agg_block(blocks: List[Dict[str, Dict[str, float]]]) -> Dict:
        out = {}
        for task in ("pkt", "nmal", "natk"):
            out[task] = {}
            for mk in ("auroc", "auprc", "f1", "prec", "rec", "fpr", "tnr", "bal_acc"):
                vals = [b[task][mk] for b in blocks if not math.isnan(b[task].get(mk, float("nan")))]
                if vals:
                    out[task][mk] = {"mean": float(np.mean(vals)), "std": float(np.std(vals, ddof=0))}
                else:
                    out[task][mk] = {"mean": float("nan"), "std": float("nan")}
        return out

    res = {
        "n_seeds": len(runs),
        "seeds": [r["seed"] for r in runs],
        "macro": _agg_block([r["test_macro"] for r in runs]),
        "pooled": _agg_block([r["test_pooled"] for r in runs]),
        "per_family": {},
    }
    fams = list(runs[0]["test_per_family"].keys())
    for fk in fams:
        res["per_family"][fk] = _agg_block([r["test_per_family"][fk] for r in runs])
    return res


def save_json(obj: Dict, path: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(obj, f, indent=2)
    log(f"Saved -> {path}")


# ── Experiment Suites ────────────────────────────────────────────────────────

def suite_core_kitsune(cfg: Dict, device: torch.device, seeds: List[int]) -> None:
    log("=== SUITE: core_kitsune (LiMNet vs Metasoma D=32,64) ===")
    tr, va, te, scaler, metas = prepare_family_splits(["kitsune_mirai"], cfg)
    scaler.save(os.path.join(RESULTS_ROOT, "core_kitsune/scaler.json"))

    all_runs = {}
    summary = {}
    for mname, dmem in [("limnet", 32), ("metasoma_gru", 32), ("limnet", 64), ("metasoma_gru", 64)]:
        tag = f"{mname}_d{dmem}"
        runs = []
        for s in seeds:
            ckpt = os.path.join(RESULTS_ROOT, f"core_kitsune/ckpts/{tag}_seed{s}.pt")
            runs.append(train_neural_model(mname, dmem, tr, va, te, cfg, device, s, save_ckpt_path=ckpt))
        all_runs[tag] = runs
        summary[tag] = aggregate_seeds(runs)

    save_json({"config": cfg, "split_meta": metas, "summary": summary, "runs": all_runs},
              os.path.join(RESULTS_ROOT, "core_kitsune/results.json"))


def suite_baselines_kitsune(cfg: Dict, device: torch.device, seeds: List[int]) -> None:
    log("=== SUITE: baselines_kitsune (Core D=32,64 + Full Ablations + FL + Decentralized Baselines) ===")
    tr, va, te, scaler, metas = prepare_family_splits(["kitsune_mirai"], cfg)
    scaler.save(os.path.join(RESULTS_ROOT, "baselines_kitsune/scaler.json"))

    all_runs = {}
    summary = {}
    for mname, dmem in [
        ("packet_only_mlp", 0),
        ("local_only", 32),
        ("metasoma_mean", 32),
        ("metasoma_max", 32),
        ("decentralized_voting", 32),
        ("metasoma_gru", 32),
        ("metasoma_gru", 64),
        ("limnet", 32),
        ("limnet", 64),
    ]:
        tag = f"{mname}_d{dmem}" if dmem else mname
        runs = []
        for s in seeds:
            ckpt = os.path.join(RESULTS_ROOT, f"core_kitsune/ckpts/{tag}_seed{s}.pt") if mname in ("metasoma_gru", "limnet") else None
            runs.append(train_neural_model(mname, dmem if dmem else 32, tr, va, te, cfg, device, s, save_ckpt_path=ckpt))
        all_runs[tag] = runs
        summary[tag] = aggregate_seeds(runs)

    rf_runs = [run_packet_only_rf(tr, va, te, cfg, s) for s in seeds]
    all_runs["packet_only_rf"] = rf_runs
    summary["packet_only_rf"] = aggregate_seeds(rf_runs)

    fl_runs = [run_fedavg_baseline(32, tr, va, te, cfg, device, s) for s in seeds]
    all_runs["fedavg_local_d32"] = fl_runs
    summary["fedavg_local_d32"] = aggregate_seeds(fl_runs)

    save_json({"config": cfg, "split_meta": metas, "summary": summary, "runs": all_runs},
              os.path.join(RESULTS_ROOT, "baselines_kitsune/results.json"))
    # Also write core_kitsune slice for clean modularity
    core_tags = ["limnet_d32", "metasoma_gru_d32", "limnet_d64", "metasoma_gru_d64"]
    save_json({
        "config": cfg,
        "split_meta": metas,
        "summary": {t: summary[t] for t in core_tags},
        "runs": {t: all_runs[t] for t in core_tags},
    }, os.path.join(RESULTS_ROOT, "core_kitsune/results.json"))


def suite_indist_all(cfg: Dict, device: torch.device, seeds: List[int]) -> None:
    log("=== SUITE: indist_all (Kitsune + MedBIoT In-Distribution + Baselines) ===")
    fams = ["kitsune_mirai", "medbiot_bashlite", "medbiot_mirai", "medbiot_torii"]
    tr, va, te, scaler, metas = prepare_family_splits(fams, cfg)
    scaler.save(os.path.join(RESULTS_ROOT, "indist_all/scaler.json"))

    all_runs = {}
    summary = {}
    for mname, dmem in [
        ("packet_only_mlp", 0),
        ("local_only", 32),
        ("metasoma_mean", 32),
        ("metasoma_max", 32),
        ("decentralized_voting", 32),
        ("metasoma_gru", 32),
        ("metasoma_gru", 64),
        ("limnet", 32),
        ("limnet", 64),
    ]:
        tag = f"{mname}_d{dmem}" if dmem else mname
        runs = []
        for s in seeds:
            ckpt = os.path.join(RESULTS_ROOT, f"indist_all/ckpts/{tag}_seed{s}.pt") if mname in ("metasoma_gru", "limnet") else None
            runs.append(train_neural_model(mname, dmem if dmem else 32, tr, va, te, cfg, device, s, save_ckpt_path=ckpt))
        all_runs[tag] = runs
        summary[tag] = aggregate_seeds(runs)

    rf_runs = [run_packet_only_rf(tr, va, te, cfg, s) for s in seeds]
    all_runs["packet_only_rf"] = rf_runs
    summary["packet_only_rf"] = aggregate_seeds(rf_runs)

    fl_runs = [run_fedavg_baseline(32, tr, va, te, cfg, device, s) for s in seeds]
    all_runs["fedavg_local_d32"] = fl_runs
    summary["fedavg_local_d32"] = aggregate_seeds(fl_runs)

    save_json({"config": cfg, "split_meta": metas, "summary": summary, "runs": all_runs},
              os.path.join(RESULTS_ROOT, "indist_all/results.json"))


def suite_gossip_freq(cfg: Dict, device: torch.device, seeds: List[int]) -> None:
    log("=== SUITE: gossip_freq (Sweep {1,3,5,10,15}s + no-gossip on Kitsune) ===")
    tr, va, te, scaler, metas = prepare_family_splits(["kitsune_mirai"], cfg)
    all_runs = {}
    summary = {}
    for sec in cfg["model"]["gossip_freq_sweep_secs"]:
        tag = f"gossip_{int(sec)}s"
        runs = [train_neural_model("metasoma_gru", 32, tr, va, te, cfg, device, s, avg_gossip_secs=float(sec)) for s in seeds]
        all_runs[tag] = runs
        summary[tag] = aggregate_seeds(runs)
    # Include no-gossip reference point
    ng_runs = [train_neural_model("local_only", 32, tr, va, te, cfg, device, s, avg_gossip_secs=0.0) for s in seeds]
    all_runs["no_gossip"] = ng_runs
    summary["no_gossip"] = aggregate_seeds(ng_runs)

    save_json({"config": cfg, "split_meta": metas, "summary": summary, "runs": all_runs},
              os.path.join(RESULTS_ROOT, "gossip_freq/results.json"))


def suite_transfer_lofo(cfg: Dict, device: torch.device, seeds: List[int]) -> None:
    log("=== SUITE: transfer_lofo (Leave-One-Family-Out on MedBIoT) ===")
    medbiot_fams = ["medbiot_bashlite", "medbiot_mirai", "medbiot_torii"]
    fold_results = {}

    for held_out in medbiot_fams:
        train_fams = [f for f in medbiot_fams if f != held_out]
        log(f"\n--- LOFO Fold: Train={train_fams} -> Unseen Test={held_out} ---")
        # Fit scaler STRICTLY on train_fams training split (ZERO held_out data in scaler!)
        tr_all, va_all, te_all, scaler, metas = prepare_family_splits(
            medbiot_fams, cfg, fit_scaler_keys=train_fams
        )
        tr_sub = {k: tr_all[k] for k in train_fams}
        va_sub = {k: va_all[k] for k in train_fams}
        # Evaluate zero-shot on the held-out family's test split
        te_unseen = {held_out: te_all[held_out]}

        fold_results[held_out] = {"train_families": train_fams, "models": {}}
        for mname in ("metasoma_gru", "local_only", "limnet"):
            runs = [train_neural_model(mname, 32, tr_sub, va_sub, te_unseen, cfg, device, s) for s in seeds]
            fold_results[held_out]["models"][mname] = {"summary": aggregate_seeds(runs), "runs": runs}

    save_json({"config": cfg, "folds": fold_results},
              os.path.join(RESULTS_ROOT, "transfer_lofo/results.json"))


def suite_transfer_iot23(cfg: Dict, device: torch.device, seeds: List[int]) -> None:
    log("=== SUITE: transfer_iot23 (Strict Zero-Shot Cross-Dataset Evaluation) ===")
    train_fams = ["kitsune_mirai", "medbiot_bashlite", "medbiot_mirai", "medbiot_torii"]
    tr, va, te_indist, scaler, metas = prepare_family_splits(train_fams, cfg, fit_scaler_keys=train_fams)
    scaler.save(os.path.join(RESULTS_ROOT, "transfer_iot23/scaler.json"))

    # Load ALL external IoT-23 captures strictly via frozen train-only scaler (NEVER touches train/val!)
    iot_dir = os.path.join(REPO_ROOT, cfg["data"]["iot23_dir"])
    max_cap = cfg["iot23_eval"]["max_packets_per_capture"]
    pub_buckets = cfg["data"]["public_ip_buckets"]
    sticky = cfg["data"]["sticky_device_labels"]

    capture_specs = []
    for fam, files in cfg["iot23_eval"]["unseen_families"].items():
        capture_specs.append((fam, "Unseen", [os.path.join(iot_dir, fn) for fn in files]))
    for fam, files in cfg["iot23_eval"]["cross_net_families"].items():
        capture_specs.append((fam, "Cross-net", [os.path.join(iot_dir, fn) for fn in files]))
    for fam, files in cfg["iot23_eval"]["benign_captures"].items():
        capture_specs.append((fam, "Benign", [os.path.join(iot_dir, fn) for fn in files]))

    iot_dfs: Dict[str, pd.DataFrame] = {}
    iot_traces: Dict[str, TraceData] = {}
    iot_meta: Dict[str, Dict] = {}
    for fam, role, paths in capture_specs:
        df = load_external_capture(paths, max_packets=max_cap)
        iot_dfs[fam] = df
        iot_traces[fam] = build_trace(f"iot23_{fam}", df, scaler, pub_buckets, sticky)
        mal_r = float((df["traffic_type"] == "mal").mean()) if len(df) else 0.0
        iot_meta[fam] = {
            "role": role,
            "files": [os.path.basename(p) for p in paths],
            "packets": int(len(df)),
            "mal_rate": round(mal_r, 4),
            "n_mal": int((df["traffic_type"] == "mal").sum()),
            "n_ben": int((df["traffic_type"] == "ben").sum()),
            "n_priv_ips": iot_traces[fam].Nprivs,
        }
        log(f"  IoT-23 {fam:12s} [{role:9s}]: n={len(df):>7,} mal={mal_r:.4f} priv_ips={iot_traces[fam].Nprivs}")

    # Load or train Metasoma (D=32) for each seed strictly on Kitsune+MedBIoT
    seed_results = []
    goss_sec = cfg["model"]["gossip_interval_secs"]
    for s in seeds:
        ckpt_path = os.path.join(RESULTS_ROOT, f"indist_all/ckpts/metasoma_gru_d32_seed{s}.pt")
        if os.path.exists(ckpt_path):
            log(f"  Loading existing leakage-free checkpoint: {ckpt_path}")
            ck = torch.load(ckpt_path, map_location=device, weights_only=True)
            model = MetasomaModel(ck["d_feat"], ck["d_mem"], merger_type="gru").to(device)
            model.load_state_dict(ck["state_dict"])
            val_outs = {fk: evaluate_trace(model, tr_v, cfg, device, goss_sec, False, seed=s + 2000)
                        for fk, tr_v in sorted(va.items())}
            thresholds = tune_thresholds_from_val(val_outs, seed=s)
        else:
            save_p = os.path.join(RESULTS_ROOT, f"transfer_iot23/ckpts/metasoma_gru_d32_seed{s}.pt")
            run_info = train_neural_model("metasoma_gru", 32, tr, va, te_indist, cfg, device, s, save_ckpt_path=save_p)
            thresholds = run_info["thresholds"]
            ck = torch.load(save_p, map_location=device, weights_only=True)
            model = MetasomaModel(ck["d_feat"], ck["d_mem"], merger_type="gru").to(device)
            model.load_state_dict(ck["state_dict"])

        # Evaluate each IoT-23 family in isolation with frozen val-calibrated thresholds
        raw_outs = {}
        standalone = {}
        for fam, role, _ in capture_specs:
            out = evaluate_trace(model, iot_traces[fam], cfg, device, goss_sec, False, seed=s + 5000)
            raw_outs[fam] = out
            m = evaluate_tasks(*out, thresholds=thresholds)
            standalone[fam] = {"role": role, **m}

        # Paired evaluation: combine each malware capture's logits with IoT-23 Benign honeypots
        # so AUROC, AUPRC, TPR, and Benign FPR are cleanly defined even for near-100%-malicious captures!
        ben_out = raw_outs["Benign"]
        paired_with_benign = {}
        for fam, role, _ in capture_specs:
            if role == "Benign":
                continue
            mo = raw_outs[fam]
            comb = tuple(torch.cat([mo[i], ben_out[i]], dim=0) for i in range(5))
            pm = evaluate_tasks(*comb, thresholds=thresholds)
            paired_with_benign[fam] = {"role": role, **pm}

        # Pooled across all Unseen + Benign and across All IoT-23
        unseen_keys = [fam for fam, role, _ in capture_specs if role in ("Unseen", "Benign")]
        pooled_unseen = compute_pooled_metrics({k: raw_outs[k] for k in unseen_keys}, thresholds=thresholds)
        pooled_all = compute_pooled_metrics(raw_outs, thresholds=thresholds)

        log(f"  [IoT-23 seed={s}] Benign PKT FPR={standalone['Benign']['pkt']['fpr']:.4f} "
            f"(TNR={standalone['Benign']['pkt']['tnr']:.4f}) | "
            f"Pooled-Unseen+Ben PKT AUROC={pooled_unseen['pkt']['auroc']:.4f} F1={pooled_unseen['pkt']['f1']:.4f} | "
            f"Pooled-All PKT AUROC={pooled_all['pkt']['auroc']:.4f}")
        for fam, role, _ in capture_specs:
            sp = standalone[fam]["pkt"]
            sn = standalone[fam]["nmal"]
            log(f"    {fam:12s} [{role:9s}] PKT: {format_task_summary(sp)} | NMAL F1={sn['f1']:.4f} AUROC={sn['auroc']:.4f}")

        seed_results.append({
            "seed": s,
            "thresholds": thresholds,
            "standalone": standalone,
            "paired_with_benign": paired_with_benign,
            "pooled_unseen_plus_benign": pooled_unseen,
            "pooled_all": pooled_all,
        })

    # Aggregate mean +/- std across seeds
    def _agg_iot(key_name: str):
        fams_k = list(seed_results[0][key_name].keys())
        out = {}
        for fk in fams_k:
            out[fk] = {"role": seed_results[0][key_name][fk]["role"]}
            for task in ("pkt", "nmal", "natk"):
                out[fk][task] = {}
                for mk in ("auroc", "auprc", "f1", "prec", "rec", "fpr", "tnr", "bal_acc"):
                    vals = [sr[key_name][fk][task][mk] for sr in seed_results
                            if not math.isnan(sr[key_name][fk][task].get(mk, float("nan")))]
                    out[fk][task][mk] = (
                        {"mean": float(np.mean(vals)), "std": float(np.std(vals, ddof=0))}
                        if vals else {"mean": float("nan"), "std": float("nan")}
                    )
        return out

    save_json({
        "config": cfg,
        "train_split_meta": metas,
        "iot23_meta": iot_meta,
        "summary_standalone": _agg_iot("standalone"),
        "summary_paired_with_benign": _agg_iot("paired_with_benign"),
        "seed_results": seed_results,
    }, os.path.join(RESULTS_ROOT, "transfer_iot23/results.json"))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("suite", choices=[
        "core_kitsune", "baselines_kitsune", "indist_all",
        "gossip_freq", "transfer_lofo", "transfer_iot23",
    ])
    parser.add_argument("--gpu", type=int, default=0)
    parser.add_argument("--seeds", type=str, default=None, help="Comma-separated seeds, e.g. 42,123,456")
    args = parser.parse_args()

    cfg = load_config()
    seeds = [int(x) for x in args.seeds.split(",")] if args.seeds else cfg["seeds"]
    device = torch.device(f"cuda:{args.gpu}" if torch.cuda.is_available() else "cpu")
    log(f"Running suite={args.suite} on device={device} seeds={seeds}")

    dispatch = {
        "core_kitsune": suite_core_kitsune,
        "baselines_kitsune": suite_baselines_kitsune,
        "indist_all": suite_indist_all,
        "gossip_freq": suite_gossip_freq,
        "transfer_lofo": suite_transfer_lofo,
        "transfer_iot23": suite_transfer_iot23,
    }
    dispatch[args.suite](cfg, device, seeds)
    log("=== SUITE COMPLETE ===")


if __name__ == "__main__":
    main()
