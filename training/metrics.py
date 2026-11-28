"""
Unambiguous, mathematically verified evaluation metrics for Metasoma R2.

Fixes Reviewer 2 Issues #5 and #6:
  - Explicitly computes binary positive-class metrics (Precision, Recall/TPR,
    Positive-Class F1, FPR, TNR/Specificity, Balanced Accuracy, AUROC, AUPRC).
  - Never reports positive-class F1 as malware detection on purely benign sets;
    reports FPR and Specificity (TNR) when n_pos == 0.
  - Tunes thresholds strictly on validation logits (fixing the index bug in train_v2.py).
  - Computes macro averages strictly as the arithmetic mean over per-family scores
    with built-in consistency assertions.
"""
import math
from typing import Dict, List, Optional, Tuple

import numpy as np
import torch
from sklearn.metrics import average_precision_score, roc_auc_score


def _to_numpy(t) -> np.ndarray:
    if isinstance(t, torch.Tensor):
        return t.detach().cpu().numpy().astype(np.float64)
    return np.asarray(t, dtype=np.float64)


def compute_binary_metrics(logits, labels, threshold: float = 0.5) -> Dict[str, float]:
    """Compute complete binary classification metrics from logits and {0,1} labels."""
    z = _to_numpy(logits).reshape(-1)
    y = _to_numpy(labels).reshape(-1)
    assert z.shape == y.shape, f"Shape mismatch: logits {z.shape} vs labels {y.shape}"

    # Numerically stable sigmoid
    probs = np.where(z >= 0, 1.0 / (1.0 + np.exp(-np.clip(z, -60, 60))),
                     np.exp(np.clip(z, -60, 60)) / (1.0 + np.exp(np.clip(z, -60, 60))))
    preds = (probs >= threshold).astype(np.float64)

    n = int(len(y))
    n_pos = int((y == 1).sum())
    n_neg = int((y == 0).sum())

    tp = float(((preds == 1) & (y == 1)).sum())
    fp = float(((preds == 1) & (y == 0)).sum())
    fn = float(((preds == 0) & (y == 1)).sum())
    tn = float(((preds == 0) & (y == 0)).sum())

    acc = (tp + tn) / max(n, 1)
    tpr = tp / n_pos if n_pos > 0 else float("nan")  # Recall / Detection rate
    tnr = tn / n_neg if n_neg > 0 else float("nan")  # Specificity
    fpr = fp / n_neg if n_neg > 0 else float("nan")  # False positive rate

    if n_pos > 0:
        prec = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        rec = tpr
        f1 = (2.0 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
    else:
        # Positive-class precision/recall/F1 are undefined when no positives exist
        prec = float("nan")
        rec = float("nan")
        f1 = float("nan")

    if n_pos > 0 and n_neg > 0:
        auroc = float(roc_auc_score(y, probs))
        auprc = float(average_precision_score(y, probs))
        bal_acc = 0.5 * (tpr + tnr)
    else:
        auroc = float("nan")
        auprc = float("nan")
        bal_acc = float("nan")

    return {
        "n": n,
        "n_pos": n_pos,
        "n_neg": n_neg,
        "pos_rate": n_pos / max(n, 1),
        "tp": int(tp),
        "fp": int(fp),
        "fn": int(fn),
        "tn": int(tn),
        "acc": float(acc),
        "bal_acc": float(bal_acc),
        "prec": float(prec),
        "rec": float(rec),
        "f1": float(f1),
        "fpr": float(fpr),
        "tnr": float(tnr),
        "auroc": float(auroc),
        "auprc": float(auprc),
        "threshold": float(threshold),
    }


def find_best_threshold(logits, labels, n_steps: int = 99) -> float:
    """Tune probability threshold on validation data maximizing positive-class F1."""
    z = _to_numpy(logits).reshape(-1)
    y = _to_numpy(labels).reshape(-1)
    assert z.shape == y.shape, f"Shape mismatch: {z.shape} vs {y.shape}"
    n_pos = int((y == 1).sum())
    n_neg = int((y == 0).sum())
    if n_pos == 0 or n_neg == 0:
        return 0.5

    probs = np.where(z >= 0, 1.0 / (1.0 + np.exp(-np.clip(z, -60, 60))),
                     np.exp(np.clip(z, -60, 60)) / (1.0 + np.exp(np.clip(z, -60, 60))))

    best_f1 = -1.0
    best_thr = 0.5
    for i in range(1, n_steps + 1):
        thr = i / (n_steps + 1)
        preds = probs >= thr
        tp = float((preds & (y == 1)).sum())
        fp = float((preds & (y == 0)).sum())
        fn = float(((~preds) & (y == 1)).sum())
        prec = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        rec = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        f1 = (2.0 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
        if f1 > best_f1:
            best_f1 = f1
            best_thr = thr
    return float(best_thr)


def tune_thresholds_from_val(
    per_family_val: Dict[str, Tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor]],
    cap_per_family: int = 10000,
    seed: int = 42,
) -> Dict[str, float]:
    """Tune thresholds on equal-weighted family validation logits without index bugs.

    Note: Ze and Ye have length M (one per observed packet);
          Zn[:, 0], Ymal, Zn[:, 1], Yatk have length 2*M (src and dst per observed packet).
    """
    rng = np.random.default_rng(seed)
    ze_list, ye_list = [], []
    zmal_list, ymal_list = [], []
    zatk_list, yatk_list = [], []

    for _, (Ze, Zn, Ye, Ymal, Yatk) in sorted(per_family_val.items()):
        Ze_n, Ye_n = _to_numpy(Ze), _to_numpy(Ye)
        Zn_n = _to_numpy(Zn).reshape(-1, 2)
        Ymal_n, Yatk_n = _to_numpy(Ymal), _to_numpy(Yatk)
        assert len(Ze_n) == len(Ye_n)
        assert len(Zn_n) == len(Ymal_n) == len(Yatk_n)

        if len(Ze_n) > cap_per_family:
            idx_e = rng.choice(len(Ze_n), size=cap_per_family, replace=False)
            ze_list.append(Ze_n[idx_e])
            ye_list.append(Ye_n[idx_e])
        else:
            ze_list.append(Ze_n)
            ye_list.append(Ye_n)

        cap_n = 2 * cap_per_family
        if len(Ymal_n) > cap_n:
            idx_n = rng.choice(len(Ymal_n), size=cap_n, replace=False)
            zmal_list.append(Zn_n[idx_n, 0])
            ymal_list.append(Ymal_n[idx_n])
            zatk_list.append(Zn_n[idx_n, 1])
            yatk_list.append(Yatk_n[idx_n])
        else:
            zmal_list.append(Zn_n[:, 0])
            ymal_list.append(Ymal_n)
            zatk_list.append(Zn_n[:, 1])
            yatk_list.append(Yatk_n)

    return {
        "pkt": find_best_threshold(np.concatenate(ze_list), np.concatenate(ye_list)),
        "nmal": find_best_threshold(np.concatenate(zmal_list), np.concatenate(ymal_list)),
        "natk": find_best_threshold(np.concatenate(zatk_list), np.concatenate(yatk_list)),
    }


def evaluate_tasks(
    Ze: torch.Tensor,
    Zn: torch.Tensor,
    Ye: torch.Tensor,
    Ymal: torch.Tensor,
    Yatk: torch.Tensor,
    thresholds: Optional[Dict[str, float]] = None,
) -> Dict[str, Dict[str, float]]:
    thr = thresholds or {"pkt": 0.5, "nmal": 0.5, "natk": 0.5}
    Zn_2d = Zn.reshape(-1, 2)
    return {
        "pkt": compute_binary_metrics(Ze, Ye, thr["pkt"]),
        "nmal": compute_binary_metrics(Zn_2d[:, 0], Ymal, thr["nmal"]),
        "natk": compute_binary_metrics(Zn_2d[:, 1], Yatk, thr["natk"]),
    }


def compute_macro_average(per_family_metrics: Dict[str, Dict[str, Dict[str, float]]]) -> Dict[str, Dict[str, float]]:
    """Compute exact unweighted arithmetic mean across families with assertions."""
    metric_keys = ["acc", "bal_acc", "prec", "rec", "f1", "fpr", "tnr", "auroc", "auprc"]
    out: Dict[str, Dict[str, float]] = {}
    families = list(per_family_metrics.keys())
    assert len(families) > 0, "Cannot compute macro average over empty family set"

    for task in ("pkt", "nmal", "natk"):
        task_avg: Dict[str, float] = {"n_families": len(families)}
        for mk in metric_keys:
            vals = [per_family_metrics[f][task][mk] for f in families]
            valid = [v for v in vals if not (isinstance(v, float) and math.isnan(v))]
            if valid:
                mean_val = float(sum(valid) / len(valid))
                # Consistency check: mean must lie within [min, max] of valid per-family values
                assert min(valid) - 1e-9 <= mean_val <= max(valid) + 1e-9, (
                    f"Macro avg inconsistency for {task}.{mk}: {mean_val} not in [{min(valid)}, {max(valid)}]"
                )
                task_avg[mk] = mean_val
                task_avg[f"{mk}_n_valid"] = len(valid)
            else:
                task_avg[mk] = float("nan")
                task_avg[f"{mk}_n_valid"] = 0
        out[task] = task_avg
    return out


def compute_pooled_metrics(
    per_family_outputs: Dict[str, Tuple[torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor, torch.Tensor]],
    thresholds: Optional[Dict[str, float]] = None,
) -> Dict[str, Dict[str, float]]:
    """Compute global pooled (micro) metrics by concatenating all family outputs."""
    Ze = torch.cat([v[0] for v in per_family_outputs.values()])
    Zn = torch.cat([v[1].reshape(-1, 2) for v in per_family_outputs.values()], dim=0)
    Ye = torch.cat([v[2] for v in per_family_outputs.values()])
    Ymal = torch.cat([v[3] for v in per_family_outputs.values()])
    Yatk = torch.cat([v[4] for v in per_family_outputs.values()])
    return evaluate_tasks(Ze, Zn, Ye, Ymal, Yatk, thresholds)


def format_task_summary(m: Dict[str, float]) -> str:
    def _f(v):
        return f"{v:.4f}" if not (isinstance(v, float) and math.isnan(v)) else "  nan "
    return (
        f"AUROC={_f(m['auroc'])} AUPRC={_f(m['auprc'])} F1={_f(m['f1'])} "
        f"Prec={_f(m['prec'])} Rec={_f(m['rec'])} FPR={_f(m['fpr'])} thr={m.get('threshold', 0.5):.2f}"
    )
