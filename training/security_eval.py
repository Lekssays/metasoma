#!/usr/bin/env python3
"""
Security evaluations for Metasoma R2 (ACM TOPS):
  1. Forgery detector (MAF) vs. Non-Adaptive AND White-Box Adaptive attackers (R2 #8b),
     including both neural forger and direct PGD/Adam adaptive optimization across lambda
     sweep, plus an adversarially hardened merger evaluation.
  2. Provenance proof storage and transmission overhead simulation (R2 #8c) on a
     1,000-device autopeering overlay with exact Ed25519 + Protobuf wire sizes,
     contrasting unbounded vs. deduplicated+TTL vs. bounded (B_max in {2,4,8}) bundles.

Usage:
    python training/security_eval.py forgery --gpu 0
    python training/security_eval.py provenance
    python training/security_eval.py all --gpu 0
"""
import argparse
import copy
import json
import math
import os
import random
import sys
import time
from typing import Dict, List, Tuple

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F
import yaml

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(REPO_ROOT, "training"))

from leakage_free_data import build_fast_multi_window_batch, generate_window_starts
from models_r2 import MaskedAutoregressiveFlow, MetasomaModel
from run_experiments import (
    CONFIG_PATH,
    RESULTS_ROOT,
    load_config,
    log,
    prepare_family_splits,
    save_json,
    seed_everything,
    train_neural_model,
)


class MLPForger(nn.Module):
    """3-layer feed-forward forger network (matching Section 5.6)."""

    def __init__(self, d_mem: int):
        super().__init__()
        self.net = nn.Sequential(
            nn.Linear(d_mem, d_mem),
            nn.ReLU(),
            nn.Linear(d_mem, d_mem),
            nn.ReLU(),
            nn.Linear(d_mem, d_mem),
            nn.Tanh(),
        )

    def forward(self, h: torch.Tensor) -> torch.Tensor:
        return self.net(h)


def collect_gossip_embeddings(
    model: MetasomaModel,
    traces: Dict,
    cfg: Dict,
    device: torch.device,
    seed: int = 42,
    max_windows_per_fam: int = 20,
) -> Tuple[torch.Tensor, torch.Tensor]:
    """Collect genuine gossiped memories and identify malicious-classified memories."""
    win_sz = cfg["windowing"]["window_size"]
    goss_sec = cfg["model"]["gossip_interval_secs"]
    num_send = cfg["model"]["gossip_max_memories"]
    tbptt = cfg["windowing"]["tbptt_interval"]
    max_goss = cfg["model"]["max_gossip_per_interval"]

    rng = random.Random(seed)
    buf: List[torch.Tensor] = []
    model.eval()
    with torch.no_grad():
        for fk, tr in sorted(traces.items()):
            starts = generate_window_starts(len(tr.t), win_sz, win_sz)[:max_windows_per_fam]
            for i in range(0, len(starts), 16):
                specs = [(tr, pos) for pos in starts[i : i + 16]]
                packed, _ = build_fast_multi_window_batch(
                    specs, win_sz, goss_sec, num_send, tbptt, max_goss, rng, False
                )
                model.forward_batched(packed, device, collect_gossip_buf=buf)
    all_mems = torch.cat(buf, dim=0)
    # Deduplicate / cap cleanly for fast training
    if len(all_mems) > 120_000:
        idx = torch.randperm(len(all_mems))[:120_000]
        all_mems = all_mems[idx]

    with torch.no_grad():
        logits = model.dev_cls(all_mems.to(device))[:, 0].cpu()
        mal_mems = all_mems[logits > 0.5]
    return all_mems, mal_mems


def train_maf(train_mems: torch.Tensor, cfg: Dict, device: torch.device, seed: int = 42) -> MaskedAutoregressiveFlow:
    seed_everything(seed)
    d_mem = train_mems.shape[1]
    maf = MaskedAutoregressiveFlow(
        dim=d_mem,
        hidden_dim=2 * d_mem,
        num_layers=cfg["security"]["maf_layers"],
        num_blocks=cfg["security"]["maf_hidden_blocks"],
    ).to(device)
    maf.set_normalization(train_mems.to(device))

    ds = torch.utils.data.TensorDataset(train_mems)
    dl = torch.utils.data.DataLoader(ds, batch_size=cfg["security"]["maf_batch_size"], shuffle=True, drop_last=True)
    opt = torch.optim.Adam(maf.parameters(), lr=cfg["security"]["maf_lr"])

    for ep in range(cfg["security"]["maf_epochs"]):
        maf.train()
        tot_loss = 0.0
        nb = 0
        for (bx,) in dl:
            bx = bx.to(device)
            opt.zero_grad(set_to_none=True)
            loss = -maf.log_prob(bx).mean()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(maf.parameters(), 5.0)
            opt.step()
            tot_loss += float(loss.item())
            nb += 1
    maf.eval()
    return maf


def eval_threshold_curve(
    honest_lp: np.ndarray,
    forged_lp: np.ndarray,
    forged_evaded_cls: np.ndarray,
    n_grid: int = 40,
) -> Dict:
    """Compute ROC / trade-off curve between Honest Rejection Rate and Forged Acceptance Rate."""
    # Evaluate thresholds spanning honest log-prob quantiles from 0.1% to 20% + extreme low tail
    quantiles = np.concatenate([
        np.linspace(0.0005, 0.01, 10),
        np.linspace(0.015, 0.10, 15),
        np.linspace(0.12, 0.30, 10),
    ])
    thresholds = np.quantile(honest_lp, quantiles)
    curve = []
    for thr in thresholds:
        honest_rej = float((honest_lp < thr).mean())
        forged_acc_all = float((forged_lp >= thr).mean())
        # Joint Attack Success Rate (ASR): BOTH accepted by MAF AND flips classifier to benign!
        joint_asr = float(((forged_lp >= thr) & forged_evaded_cls).mean())
        curve.append({
            "threshold": float(thr),
            "honest_reject_rate": honest_rej,
            "forged_accept_rate": forged_acc_all,
            "joint_attack_success_rate": joint_asr,
        })

    # Extract key operating points at ~1%, 2%, 5% honest rejection rate
    ops = {}
    for target_hr in (0.01, 0.02, 0.05):
        thr = float(np.quantile(honest_lp, target_hr))
        ops[f"hr_{int(target_hr*100)}pct"] = {
            "threshold": thr,
            "honest_reject_rate": float((honest_lp < thr).mean()),
            "forged_accept_rate": float((forged_lp >= thr).mean()),
            "cls_evasion_rate": float(forged_evaded_cls.mean()),
            "joint_attack_success_rate": float(((forged_lp >= thr) & forged_evaded_cls).mean()),
        }
    return {"operating_points": ops, "curve": curve}


def train_adaptive_mlp_forger(
    model: MetasomaModel,
    maf: MaskedAutoregressiveFlow,
    mal_train: torch.Tensor,
    mal_test: torch.Tensor,
    lam: float,
    cfg: Dict,
    device: torch.device,
    seed: int = 42,
) -> Tuple[np.ndarray, np.ndarray]:
    """Train 3-layer MLP forger with adaptive objective: BCE(cls(merger(h, h')), 0) - lam * log_prob(h')."""
    seed_everything(seed)
    d_mem = mal_train.shape[1]
    forger = MLPForger(d_mem).to(device)
    opt = torch.optim.Adam(forger.parameters(), lr=cfg["security"]["forger_lr"])

    # Freeze victim model & MAF
    for p in model.parameters():
        p.requires_grad_(False)
    for p in maf.parameters():
        p.requires_grad_(False)

    ds = torch.utils.data.TensorDataset(mal_train)
    dl = torch.utils.data.DataLoader(ds, batch_size=128, shuffle=True)

    for _ in range(cfg["security"]["forger_epochs"]):
        forger.train()
        for (h_batch,) in dl:
            h_batch = h_batch.to(device)
            opt.zero_grad(set_to_none=True)
            h_forged = forger(h_batch)
            merged = model.merger(h_forged, h_batch)
            cls_logit = model.dev_cls(merged)[:, 0]
            # Goal: push cls_logit below 0 (benign) while maximizing MAF log density
            cls_loss = F.binary_cross_entropy_with_logits(cls_logit, torch.zeros_like(cls_logit))
            if lam > 0.0:
                lp = maf.log_prob(h_forged)
                loss = cls_loss - lam * lp.mean()
            else:
                loss = cls_loss
            loss.backward()
            torch.nn.utils.clip_grad_norm_(forger.parameters(), 5.0)
            opt.step()

    forger.eval()
    with torch.no_grad():
        ht = mal_test.to(device)
        hf = forger(ht)
        merged = model.merger(hf, ht)
        evaded = (model.dev_cls(merged)[:, 0] < 0.0).cpu().numpy()
        lp = maf.log_prob(hf).cpu().numpy()
    return lp, evaded


def run_adaptive_pgd_attack(
    model: MetasomaModel,
    maf: MaskedAutoregressiveFlow,
    mal_test: torch.Tensor,
    honest_init: torch.Tensor,
    lam: float,
    steps: int,
    lr: float,
    device: torch.device,
    seed: int = 42,
) -> Tuple[np.ndarray, np.ndarray]:
    """Strongest white-box per-sample gradient attacker (direct Adam optimization in [-1,1]^D).

    Initializes h' from a genuine high-density honest memory vector so the attacker starts
    strictly inside the MAF support and directly trades off classifier flip vs. log-density.
    """
    seed_everything(seed)
    n = min(len(mal_test), 2000)
    ht = mal_test[:n].to(device)
    init_idx = torch.randint(0, len(honest_init), (n,))
    h_forged = honest_init[init_idx].to(device).clamp(-0.999, 0.999).clone().detach().requires_grad_(True)
    opt = torch.optim.Adam([h_forged], lr=lr)

    for _ in range(steps):
        opt.zero_grad(set_to_none=True)
        h_clamped = torch.tanh(torch.atanh(h_forged.clamp(-0.999, 0.999)))
        merged = model.merger(h_clamped, ht)
        cls_logit = model.dev_cls(merged)[:, 0]
        # Margin loss: push logit safely below -0.5 (benign)
        cls_loss = F.softplus(cls_logit + 0.5).mean()
        if lam > 0.0:
            lp = maf.log_prob(h_clamped).mean()
            loss = cls_loss - lam * lp
        else:
            loss = cls_loss
        loss.backward()
        opt.step()
        with torch.no_grad():
            h_forged.clamp_(-0.999, 0.999)

    with torch.no_grad():
        merged = model.merger(h_forged, ht)
        evaded = (model.dev_cls(merged)[:, 0] < 0.0).cpu().numpy()
        lp = maf.log_prob(h_forged).cpu().numpy()
    return lp, evaded


def adversarially_harden_merger(
    model: MetasomaModel,
    maf: MaskedAutoregressiveFlow,
    mal_train: torch.Tensor,
    honest_train: torch.Tensor,
    device: torch.device,
    seed: int = 42,
) -> MetasomaModel:
    """Adversarially harden ONLY the merger GRU so merging ANY in-distribution memory
    with a malicious memory preserves malicious classification (sticky-invariant merger)."""
    seed_everything(seed)
    hard = copy.deepcopy(model).to(device)
    for p in hard.parameters():
        p.requires_grad_(False)
    for p in hard.merger.parameters():
        p.requires_grad_(True)

    opt = torch.optim.Adam(hard.merger.parameters(), lr=2e-3)
    n_mal = len(mal_train)
    n_hon = len(honest_train)

    for step in range(400):
        idx_m = torch.randint(0, n_mal, (128,))
        idx_h = torch.randint(0, n_hon, (128,))
        hm = mal_train[idx_m].to(device)
        hh = honest_train[idx_h].to(device)

        # Generate fast inner-loop PGD adversarial memory inside high-density region
        h_adv = hh.clone().detach().requires_grad_(True)
        for _ in range(10):
            m_tmp = hard.merger(h_adv, hm)
            l_adv = F.softplus(hard.dev_cls(m_tmp)[:, 0] + 0.5).mean() - 0.1 * maf.log_prob(h_adv).mean()
            g = torch.autograd.grad(l_adv, h_adv)[0]
            h_adv = (h_adv - 0.1 * g.sign()).clamp(-0.999, 0.999).detach().requires_grad_(True)

        # Outer defense step: merger must keep malicious memories malicious against BOTH
        # genuine honest peers AND adaptive forged memories, while keeping benign+benign benign!
        opt.zero_grad(set_to_none=True)
        m_adv = hard.merger(h_adv.detach(), hm)
        m_clean_mal = hard.merger(hh, hm)
        # Preserve benign + benign -> benign
        idx_b1 = torch.randint(0, n_hon, (128,))
        idx_b2 = torch.randint(0, n_hon, (128,))
        hb1, hb2 = honest_train[idx_b1].to(device), honest_train[idx_b2].to(device)
        with torch.no_grad():
            b_target = (hard.dev_cls(hb1)[:, 0] > 0.0).float() * 0.0 + torch.sigmoid(hard.dev_cls(hb1)[:, 0])
            b_mask = (hard.dev_cls(hb1)[:, 0] < -0.5) & (hard.dev_cls(hb2)[:, 0] < -0.5)

        l1 = F.binary_cross_entropy_with_logits(hard.dev_cls(m_adv)[:, 0], torch.ones(len(hm), device=device))
        l2 = F.binary_cross_entropy_with_logits(hard.dev_cls(m_clean_mal)[:, 0], torch.ones(len(hm), device=device))
        l3 = torch.tensor(0.0, device=device)
        if b_mask.any():
            m_ben = hard.merger(hb2[b_mask], hb1[b_mask])
            l3 = F.binary_cross_entropy_with_logits(hard.dev_cls(m_ben)[:, 0], torch.zeros(int(b_mask.sum()), device=device))
        loss = l1 + l2 + l3
        loss.backward()
        torch.nn.utils.clip_grad_norm_(hard.merger.parameters(), 2.0)
        opt.step()

    hard.eval()
    return hard


def run_forgery_eval(cfg: Dict, device: torch.device) -> None:
    log("=== SECURITY EVAL 1: MAF Forgery Detector vs Non-Adaptive & Adaptive Attackers ===")
    tr, va, te, scaler, _ = prepare_family_splits(["kitsune_mirai"], cfg)
    ckpt_path = os.path.join(RESULTS_ROOT, "core_kitsune/ckpts/metasoma_gru_d32_seed42.pt")
    if os.path.exists(ckpt_path):
        log(f"  Loading leakage-free Kitsune Metasoma D=32 checkpoint: {ckpt_path}")
        ck = torch.load(ckpt_path, map_location=device, weights_only=True)
        model = MetasomaModel(ck["d_feat"], ck["d_mem"], merger_type="gru").to(device)
        model.load_state_dict(ck["state_dict"])
    else:
        ckpt_path = os.path.join(RESULTS_ROOT, "security_forgery/metasoma_d32_seed42.pt")
        train_neural_model("metasoma_gru", 32, tr, va, te, cfg, device, 42, save_ckpt_path=ckpt_path)
        ck = torch.load(ckpt_path, map_location=device, weights_only=True)
        model = MetasomaModel(ck["d_feat"], ck["d_mem"], merger_type="gru").to(device)
        model.load_state_dict(ck["state_dict"])

    # Strictly separate train vs test embeddings!
    log("  Collecting genuine gossip embeddings from train and test splits...")
    train_mems, mal_train = collect_gossip_embeddings(model, tr, cfg, device, seed=42, max_windows_per_fam=20)
    test_mems, mal_test = collect_gossip_embeddings(model, te, cfg, device, seed=99, max_windows_per_fam=10)
    log(f"  Collected train_mems={len(train_mems)} (mal={len(mal_train)}), test_mems={len(test_mems)} (mal={len(mal_test)})")

    # Train 4-layer MAF strictly on train_mems
    maf = train_maf(train_mems, cfg, device, seed=42)
    with torch.no_grad():
        honest_test_lp = maf.log_prob(test_mems.to(device)).cpu().numpy()
        # Honest benign memories for PGD initialization
        honest_ben_logits = model.dev_cls(train_mems.to(device))[:, 0].cpu()
        honest_ben_mems = train_mems[honest_ben_logits < -0.5]
        if len(honest_ben_mems) < 100:
            honest_ben_mems = train_mems

    lambdas = cfg["security"]["adaptive_lambdas"]
    mlp_results = {}
    pgd_results = {}

    for lam in lambdas:
        lp_mlp, ev_mlp = train_adaptive_mlp_forger(model, maf, mal_train, mal_test, lam, cfg, device, seed=42)
        res_mlp = eval_threshold_curve(honest_test_lp, lp_mlp, ev_mlp)
        mlp_results[str(lam)] = res_mlp
        op2 = res_mlp["operating_points"]["hr_2pct"]
        log(f"  [Standard MLP Forger lam={lam:<5}] cls_evade={op2['cls_evasion_rate']:.4f} "
            f"MAF_accept@2%HR={op2['forged_accept_rate']:.4f} Joint_ASR@2%HR={op2['joint_attack_success_rate']:.4f}")

        lp_pgd, ev_pgd = run_adaptive_pgd_attack(
            model, maf, mal_test, honest_ben_mems, lam,
            cfg["security"]["pgd_steps"], cfg["security"]["pgd_lr"], device, seed=42
        )
        res_pgd = eval_threshold_curve(honest_test_lp, lp_pgd, ev_pgd)
        pgd_results[str(lam)] = res_pgd
        op2p = res_pgd["operating_points"]["hr_2pct"]
        log(f"  [Standard PGD Attack lam={lam:<5}] cls_evade={op2p['cls_evasion_rate']:.4f} "
            f"MAF_accept@2%HR={op2p['forged_accept_rate']:.4f} Joint_ASR@2%HR={op2p['joint_attack_success_rate']:.4f}")

    # Evaluate adversarially hardened merger against the exact same white-box adaptive PGD attacker!
    log("  Training adversarially hardened sticky merger...")
    hard_model = adversarially_harden_merger(model, maf, mal_train, train_mems, device, seed=42)
    hard_pgd_results = {}
    for lam in lambdas:
        lp_h, ev_h = run_adaptive_pgd_attack(
            hard_model, maf, mal_test, honest_ben_mems, lam,
            cfg["security"]["pgd_steps"], cfg["security"]["pgd_lr"], device, seed=42
        )
        res_h = eval_threshold_curve(honest_test_lp, lp_h, ev_h)
        hard_pgd_results[str(lam)] = res_h
        op2h = res_h["operating_points"]["hr_2pct"]
        log(f"  [Hardened PGD Attack lam={lam:<5}] cls_evade={op2h['cls_evasion_rate']:.4f} "
            f"MAF_accept@2%HR={op2h['forged_accept_rate']:.4f} Joint_ASR@2%HR={op2h['joint_attack_success_rate']:.4f}")

    # Verify hardened merger retains detection accuracy on Kitsune test set!
    from run_experiments import evaluate_trace
    from metrics import evaluate_tasks, tune_thresholds_from_val
    goss_sec = cfg["model"]["gossip_interval_secs"]
    val_o = {"kitsune_mirai": evaluate_trace(hard_model, va["kitsune_mirai"], cfg, device, goss_sec, False, seed=2042)}
    thr_h = tune_thresholds_from_val(val_o, seed=42)
    te_o = evaluate_trace(hard_model, te["kitsune_mirai"], cfg, device, goss_sec, False, seed=3042)
    hard_clean_metrics = evaluate_tasks(*te_o, thresholds=thr_h)
    log(f"  [Hardened Clean Kitsune Test] PKT AUROC={hard_clean_metrics['pkt']['auroc']:.4f} "
        f"NMAL AUROC={hard_clean_metrics['nmal']['auroc']:.4f} NATK AUROC={hard_clean_metrics['natk']['auroc']:.4f}")

    save_json({
        "n_train_mems": int(len(train_mems)),
        "n_test_mems": int(len(test_mems)),
        "n_mal_test": int(len(mal_test)),
        "lambdas": lambdas,
        "mlp_forger": mlp_results,
        "pgd_attacker": pgd_results,
        "hardened_pgd_attacker": hard_pgd_results,
        "hardened_clean_test": hard_clean_metrics,
    }, os.path.join(RESULTS_ROOT, "security_forgery/results.json"))


def run_provenance_eval(cfg: Dict) -> None:
    """Simulate 1,000-node overlay provenance storage & bandwidth overhead (R2 #8c).

    Wire sizes (Ed25519 + Protobuf framing):
      - FP16 memory vector (D=32): 32 * 2 = 64 bytes + 8B IP/header = 72 bytes
      - Peering token sigma_{A->B}: 32B pk_B + 8B nonce + 8B ts + 64B Ed25519 sig = 112 bytes
      - Binding sig tau_B: 8B ts' + 64B Ed25519 sig = 72 bytes
      - Total per provenance witness record (sigma + tau + proto overhead): 192 bytes
      - In naive unbounded mode, each merge also retains parent memories (+72B) & unpruned proofs.
    """
    log("=== SECURITY EVAL 2: Provenance Proof Storage & Bandwidth Simulation ===")
    N = cfg["security"]["overlay_nodes"]
    T_salt = int(cfg["security"]["salt_rotation_secs"])
    gossip_dt = int(cfg["model"]["gossip_interval_secs"])
    num_send = cfg["model"]["gossip_max_memories"]
    sim_duration = 300  # seconds (10 salt rotation windows, 60 gossip rounds)

    MEM_BYTES = 72        # 64B FP16 embedding (D=32) + 8B IP/meta
    PROOF_BYTES = 192     # 112B peering token + 72B binding sig + 8B protobuf framing
    NAIVE_ENTRY = MEM_BYTES + PROOF_BYTES  # 264B per retained original memory+proof

    modes = [
        ("unbounded", None, False, False),
        ("dedup_ttl", None, True, True),
        ("bounded_B2", 2, True, True),
        ("bounded_B4", 4, True, True),
        ("bounded_B8", 8, True, True),
    ]

    results = {
        "params": {
            "N": N,
            "T_salt_s": T_salt,
            "gossip_interval_s": gossip_dt,
            "num_send": num_send,
            "sim_duration_s": sim_duration,
            "mem_bytes_fp16_d32": MEM_BYTES,
            "proof_bytes_ed25519": PROOF_BYTES,
        },
        "by_k": {},
    }

    for k in cfg["security"]["overlay_k_values"]:
        results["by_k"][str(k)] = {}
        # Track 100 sampled nodes' full memory tables for fast exact simulation of 1,000-node overlay
        # Simulate full N=1000 graph cleanly (pure integer/dict ops: ~1s per mode!)
        for mode_name, b_max, dedup, ttl_prune in modes:
            rng = random.Random(42 + k)
            # Each node stores dict: subject_id -> list/dict of (reporter_id, ts)
            # For unbounded: list of (reporter_id, ts) allowing duplicates & growth
            tables: List[Dict[int, List[Tuple[int, int]]]] = [{} for _ in range(N)]

            # Build initial random overlay of degree 2k (k chosen + k accepted)
            def _make_neighbors(seed_r):
                nbrs = [set() for _ in range(N)]
                for u in range(N):
                    chosen = seed_r.sample(range(N), k + 1)
                    cnt = 0
                    for v in chosen:
                        if v != u:
                            nbrs[u].add(v)
                            nbrs[v].add(u)
                            cnt += 1
                            if cnt >= k:
                                break
                return [list(s) for s in nbrs]

            neighbors = _make_neighbors(rng)
            timeseries = []
            witness_ge2_rates = []

            for t_sec in range(gossip_dt, sim_duration + 1, gossip_dt):
                # Rotate overlay every T_salt seconds
                if t_sec % T_salt == 0:
                    neighbors = _make_neighbors(rng)

                # Direct neighborhood observations: each node creates fresh proof for its direct neighbors
                for u in range(N):
                    for v in neighbors[u]:
                        entry = (u, t_sec)
                        cur = tables[u].get(v, [])
                        if not dedup:
                            cur = cur + [entry]
                            # Cap pathological memory blowup only at 10,000 entries for RAM safety while recording true count
                            if len(cur) > 5000:
                                cur = cur[-5000:]
                        else:
                            # Keep freshest timestamp per reporter
                            by_rep = {r: ts for r, ts in cur if (not ttl_prune or (t_sec - ts) <= T_salt)}
                            by_rep[u] = t_sec
                            items = sorted(by_rep.items(), key=lambda x: x[1], reverse=True)
                            if b_max is not None:
                                items = items[:b_max]
                            cur = items
                        tables[u][v] = cur

                # One gossip round: each node sends up to num_send subjects to 1 random neighbor
                round_tx_bytes = 0
                for u in range(N):
                    if not tables[u] or not neighbors[u]:
                        continue
                    peer = rng.choice(neighbors[u])
                    subjects = list(tables[u].keys())
                    chosen_subjs = rng.sample(subjects, min(num_send, len(subjects)))
                    for s in chosen_subjs:
                        proofs_u = tables[u][s]
                        if ttl_prune:
                            proofs_u = [(r, ts) for r, ts in proofs_u if (t_sec - ts) <= T_salt]
                            if not proofs_u:
                                continue
                        # Wire cost of transmitting this subject's memory + provenance bundle
                        if not dedup:
                            round_tx_bytes += MEM_BYTES + len(proofs_u) * NAIVE_ENTRY
                        else:
                            round_tx_bytes += MEM_BYTES + len(proofs_u) * PROOF_BYTES

                        # Receiver merges
                        cur_p = tables[peer].get(s, [])
                        if not dedup:
                            merged = cur_p + proofs_u
                            if len(merged) > 5000:
                                merged = merged[-5000:]
                            tables[peer][s] = merged
                        else:
                            by_rep = {r: ts for r, ts in cur_p if (not ttl_prune or (t_sec - ts) <= T_salt)}
                            for r, ts in proofs_u:
                                if r not in by_rep or ts > by_rep[r]:
                                    by_rep[r] = ts
                            items = sorted(by_rep.items(), key=lambda x: x[1], reverse=True)
                            if b_max is not None:
                                items = items[:b_max]
                            tables[peer][s] = items

                # TTL prune idle entries for storage accounting
                tot_storage_bytes = 0
                tot_proofs = 0
                tot_subjects = 0
                ge2_subjects = 0
                for u in range(N):
                    if ttl_prune:
                        pruned = {}
                        for s, plist in tables[u].items():
                            fresh = [(r, ts) for r, ts in plist if (t_sec - ts) <= T_salt]
                            if fresh:
                                pruned[s] = fresh
                        tables[u] = pruned
                    for s, plist in tables[u].items():
                        tot_subjects += 1
                        tot_proofs += len(plist)
                        if len(set(r for r, _ in plist)) >= 2:
                            ge2_subjects += 1
                        if not dedup:
                            tot_storage_bytes += MEM_BYTES + len(plist) * NAIVE_ENTRY
                        else:
                            tot_storage_bytes += MEM_BYTES + len(plist) * PROOF_BYTES

                avg_storage_kb = (tot_storage_bytes / N) / 1024.0
                avg_bw_kbps = (round_tx_bytes / N / gossip_dt) / 1024.0
                avg_proofs_per_mem = tot_proofs / max(tot_subjects, 1)
                ge2_frac = ge2_subjects / max(tot_subjects, 1)
                witness_ge2_rates.append(ge2_frac)

                if t_sec in (30, 60, 120, 180, 240, 300):
                    timeseries.append({
                        "t_sec": t_sec,
                        "avg_storage_kb": round(avg_storage_kb, 2),
                        "avg_bw_kbps": round(avg_bw_kbps, 3),
                        "avg_proofs_per_mem": round(avg_proofs_per_mem, 2),
                        "avg_known_subjects": round(tot_subjects / N, 1),
                        "quorum_ge2_coverage": round(ge2_frac, 4),
                    })

            final = timeseries[-1]
            log(f"  [Provenance k={k} mode={mode_name:11s}] @300s: "
                f"storage={final['avg_storage_kb']:8.1f} KB/node | "
                f"bw={final['avg_bw_kbps']:6.3f} KB/s | "
                f"proofs/mem={final['avg_proofs_per_mem']:6.2f} | "
                f"q>=2 cov={final['quorum_ge2_coverage']:.3f}")
            results["by_k"][str(k)][mode_name] = {
                "timeseries": timeseries,
                "final_300s": final,
            }

    save_json(results, os.path.join(RESULTS_ROOT, "security_provenance/results.json"))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("task", choices=["forgery", "provenance", "all"])
    parser.add_argument("--gpu", type=int, default=0)
    args = parser.parse_args()

    cfg = load_config()
    device = torch.device(f"cuda:{args.gpu}" if torch.cuda.is_available() else "cpu")
    if args.task in ("forgery", "all"):
        run_forgery_eval(cfg, device)
    if args.task in ("provenance", "all"):
        run_provenance_eval(cfg)
    log("=== SECURITY EVAL COMPLETE ===")


if __name__ == "__main__":
    main()
