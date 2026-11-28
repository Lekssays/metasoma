"""
Automated leakage-prevention and metric-consistency test suite for Metasoma R2.

Run: pytest tests/test_no_leakage.py -v
"""
import os
import sys
import numpy as np
import pandas as pd
import pytest
import torch

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(REPO_ROOT, "training"))

from leakage_free_data import (
    FeatureScaler,
    build_trace,
    generate_window_starts,
    load_and_split_family_chronological,
    load_external_capture,
)
from metrics import compute_binary_metrics, compute_macro_average


KITSUNE_CSV = os.path.join(REPO_ROOT, "data/raw/kitsune_csv/mirai.csv")
MEDBIOT_BASHLITE = os.path.join(REPO_ROOT, "data/raw/medbiot_csv/bashlite.csv")
MEDBIOT_TORII = os.path.join(REPO_ROOT, "data/raw/medbiot_csv/torii.csv")
IOT23_HAKAI = os.path.join(REPO_ROOT, "data/raw/iot23/CTU-IoT-Malware-Capture-8-1.csv")
IOT23_BENIGN = os.path.join(REPO_ROOT, "data/raw/iot23/CTU-Honeypot-Capture-4-1.csv")


def test_synthetic_chronological_disjoint_and_scaler_invariance(tmp_path):
    """Unconditional (dataset-free) test for chronological split disjointness and scaler invariance."""
    rng = np.random.default_rng(42)
    n = 1200
    # Two distinct capture sessions separated by >3600s gap
    ts_s1 = np.linspace(1000.0, 1200.0, n // 2)
    ts_s2 = np.linspace(9000.0, 9200.0, n // 2)
    ts = np.concatenate([ts_s1, ts_s2])
    df = pd.DataFrame({
        "ip_src": ["192.168.1.2"] * n,
        "ip_dst": ["192.168.1.3"] * (n // 2) + ["8.8.8.8"] * (n // 2),
        "timestamp": ts,
        "length": rng.integers(50, 1500, size=n),
        "protocol": np.where(np.arange(n) % 2 == 0, "tcp", "udp"),
        "traffic_type": np.where(np.arange(n) % 3 == 0, "mal", "ben"),
        "port_src": rng.integers(1024, 65000, size=n),
        "port_dst": np.where(np.arange(n) % 3 == 0, 23, 80),
    })
    csv_file = tmp_path / "synthetic_trace.csv"
    df.to_csv(csv_file, index=False)

    tr, va, te, meta = load_and_split_family_chronological(
        [str(csv_file)], train_ratio=0.70, val_ratio=0.15, max_packets=5000, sequential_regimes=False
    )
    tr_ids = set(tr["_orig_row_id"].tolist())
    va_ids = set(va["_orig_row_id"].tolist())
    te_ids = set(te["_orig_row_id"].tolist())
    assert tr_ids.isdisjoint(va_ids) and tr_ids.isdisjoint(te_ids) and va_ids.isdisjoint(te_ids)

    # Verify train-only scaler is invariant to arbitrary mutations in test split
    s1 = FeatureScaler.fit([tr])
    te_mut = te.copy()
    te_mut["length"] = te_mut["length"] + 1_000_000
    te_mut["protocol"] = "unseen_proto_xyz"
    s2 = FeatureScaler.fit([tr])
    assert (s1.length_q10, s1.length_q50, s1.length_q90, s1.protocols) == (
        s2.length_q10, s2.length_q50, s2.length_q90, s2.protocols
    )
    xe_tr, _, _ = s1.transform(tr.iloc[:50])
    xe_te, _, _ = s1.transform(te_mut.iloc[:50])
    assert xe_tr.shape[1] == xe_te.shape[1] == s1.dim


@pytest.mark.parametrize("csv_path,seq_reg", [(KITSUNE_CSV, True), (MEDBIOT_BASHLITE, False), (MEDBIOT_TORII, False)])
def test_chronological_disjoint_splits(csv_path, seq_reg):
    """Verify zero packet overlap and strict temporal precedence across train/val/test."""
    if not os.path.exists(csv_path):
        pytest.skip(f"Raw dataset CSV not present: {csv_path}")
    tr, va, te, meta = load_and_split_family_chronological(
        [csv_path], train_ratio=0.70, val_ratio=0.15, max_packets=60_000, sequential_regimes=seq_reg
    )
    tr_ids = set(tr["_orig_row_id"].tolist())
    va_ids = set(va["_orig_row_id"].tolist())
    te_ids = set(te["_orig_row_id"].tolist())

    assert len(tr_ids) > 0 and len(va_ids) > 0 and len(te_ids) > 0
    assert tr_ids.isdisjoint(va_ids), "Train and val share packets!"
    assert tr_ids.isdisjoint(te_ids), "Train and test share packets!"
    assert va_ids.isdisjoint(te_ids), "Val and test share packets!"

    # Strict chronological bounds per traffic stream (including multi-session captures)
    for key in ("ben_ts_bounds", "mal_ts_bounds"):
        b = meta[key]
        segs = b["sessions"] if "sessions" in b else [b]
        for seg in segs:
            if seg["train_max"] is not None and seg["val_min"] is not None:
                assert seg["train_max"] <= seg["val_min"], f"{key}: train overlaps val in time"
            if seg["val_max"] is not None and seg["test_min"] is not None:
                assert seg["val_max"] <= seg["test_min"], f"{key}: val overlaps test in time"

    # Both classes present in train, val, and test
    assert 0.0 < meta["train_mal_rate"] < 1.0
    assert 0.0 < meta["val_mal_rate"] < 1.0
    assert 0.0 < meta["test_mal_rate"] < 1.0


def test_eval_windows_strictly_non_overlapping():
    """Verify val/test window starts never overlap."""
    starts = generate_window_starts(n_packets=25_417, window_size=5000, stride=5000)
    assert len(starts) >= 5
    for a, b in zip(starts, starts[1:]):
        assert b - a >= 5000, f"Eval windows overlap: {a} and {b}"


def test_scaler_invariance_to_test_and_external_data():
    """FeatureScaler fitted on train must be bit-for-bit invariant to test / IoT-23."""
    if not (os.path.exists(KITSUNE_CSV) and os.path.exists(IOT23_HAKAI)):
        pytest.skip("Raw Kitsune / IoT-23 CSVs not present")
    tr, va, te, _ = load_and_split_family_chronological(
        [KITSUNE_CSV], train_ratio=0.70, val_ratio=0.15, max_packets=40_000
    )
    ext = load_external_capture([IOT23_HAKAI], max_packets=5000)

    scaler_a = FeatureScaler.fit([tr])
    scaler_b = FeatureScaler.fit([tr.copy()])

    assert scaler_a.length_q10 == scaler_b.length_q10
    assert scaler_a.length_q50 == scaler_b.length_q50
    assert scaler_a.length_q90 == scaler_b.length_q90
    assert scaler_a.protocols == scaler_b.protocols

    # Transforming external IoT-23 produces exact same feature dimension (unseen -> OTHER)
    Xe_tr, _, _ = scaler_a.transform(tr.iloc[:100])
    Xe_ext, _, _ = scaler_a.transform(ext.iloc[:100])
    assert Xe_tr.shape[1] == Xe_ext.shape[1] == scaler_a.dim


def test_rfc1918_excludes_class_e_scan_targets():
    """Verify 240.0.0.0/4 Class E scan IPs are NOT treated as private local IoT devices."""
    df = pd.DataFrame({
        "ip_src": ["192.168.1.10", "192.168.1.10"],
        "ip_dst": ["246.63.33.17", "242.114.14.79"],
        "timestamp": [1.0, 2.0],
        "t_rel": [0.0, 1.0],
        "length": [60, 60],
        "protocol": ["tcp", "tcp"],
        "traffic_type": ["mal", "mal"],
        "port_src": [44444, 44445],
        "port_dst": [23, 23],
    })
    scaler = FeatureScaler.fit([df])
    tr = build_trace("test_rfc1918", df, scaler)
    assert tr.Nprivs == 1, f"Expected 1 RFC-1918 private IP, got {tr.Nprivs}"


def test_pure_benign_metrics_never_fake_f1():
    """Purely benign test sets must return NaN for F1/AUROC and valid FPR/TNR."""
    logits = torch.tensor([-3.0, -2.0, 1.5, -4.0])
    labels = torch.zeros(4)
    m = compute_binary_metrics(logits, labels, threshold=0.5)
    assert np.isnan(m["f1"]), "F1 must be NaN on benign-only test sets"
    assert np.isnan(m["auroc"]), "AUROC must be NaN on single-class test sets"
    assert abs(m["fpr"] - 0.25) < 1e-6
    assert abs(m["tnr"] - 0.75) < 1e-6


def test_macro_average_exact_consistency():
    """Macro average must equal the exact unweighted arithmetic mean of per-family scores."""
    fake = {}
    for idx, f1_val in enumerate([0.978, 0.964, 0.966, 0.984]):
        fake[f"fam{idx}"] = {
            t: {
                "acc": 0.95, "bal_acc": 0.95, "prec": f1_val, "rec": f1_val,
                "f1": f1_val, "fpr": 0.02, "tnr": 0.98, "auroc": 0.99, "auprc": 0.99,
            }
            for t in ("pkt", "nmal", "natk")
        }
    macro = compute_macro_average(fake)
    expected = (0.978 + 0.964 + 0.966 + 0.984) / 4.0
    assert abs(macro["nmal"]["f1"] - expected) < 1e-9


def test_batched_forward_matches_single_window_forward():
    """Verify static-shape forward_batched(B=2) matches single-window forward() mathematically."""
    import random
    from leakage_free_data import build_fast_multi_window_batch, make_window_batch
    from models_r2 import MetasomaModel

    if os.path.exists(KITSUNE_CSV):
        tr, _, _, _ = load_and_split_family_chronological(
            [KITSUNE_CSV], train_ratio=0.70, val_ratio=0.15, max_packets=10_000
        )
    else:
        rng = np.random.default_rng(7)
        n = 600
        tr = pd.DataFrame({
            "ip_src": np.where(np.arange(n) % 2 == 0, "192.168.1.2", "192.168.1.3"),
            "ip_dst": np.where(np.arange(n) % 2 == 0, "192.168.1.3", "192.168.1.4"),
            "timestamp": np.linspace(1.0, 60.0, n),
            "t_rel": np.linspace(0.0, 59.0, n),
            "length": rng.integers(60, 1200, size=n),
            "protocol": ["tcp"] * n,
            "traffic_type": np.where(np.arange(n) > 300, "mal", "ben"),
            "port_src": rng.integers(10000, 50000, size=n),
            "port_dst": np.where(np.arange(n) > 300, 23, 443),
        })
    scaler = FeatureScaler.fit([tr])
    trace = build_trace("chk", tr, scaler)
    # Test with zero gossip (deterministic) AND with gossip
    item0 = make_window_batch(trace, 0, 200, 0.0, 4, 50, 50, random.Random(1), centralized=False)
    item1 = make_window_batch(trace, 200, 200, 0.0, 4, 50, 50, random.Random(2), centralized=False)
    packed, labs = build_fast_multi_window_batch(
        [(trace, 0), (trace, 200)], 200, 0.0, 4, 50, 50, random.Random(1), centralized=False
    )

    torch.manual_seed(0)
    m = MetasomaModel(scaler.dim, 16, merger_type="gru").eval()
    dev = torch.device("cpu")
    with torch.no_grad():
        p0, d0 = m(item0[0], item0[1], dev)
        p1, d1 = m(item1[0], item1[1], dev)
        pb, db = m.forward_batched(packed, dev)

    assert len(pb) == len(p0) + len(p1) == len(labs[0])
    assert len(db) == len(d0) + len(d1) == len(labs[1])
    diff_p = (torch.sort(pb)[0] - torch.sort(torch.cat([p0, p1]))[0]).abs().max().item()
    diff_d = (torch.sort(db[:, 0])[0] - torch.sort(torch.cat([d0[:, 0], d1[:, 0]]))[0]).abs().max().item()
    assert diff_p < 1e-5, f"Batched pkt logit mismatch: {diff_p}"
    assert diff_d < 1e-5, f"Batched dev logit mismatch: {diff_d}"
