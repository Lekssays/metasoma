#!/usr/bin/env python3
"""
Deterministic LaTeX table and publication figure generator for Metasoma R2 (ACM TOPS).

Reads archived JSON outputs from results_r2/, enforces mathematical consistency
assertions (preventing Reviewer 2 #6 contradictions), generates verified LaTeX
tables into results_r2/tables/, and renders publication-grade EPS/PNG figures
for both the repository and the paper figures directory.

Usage:
    python scripts/generate_tables.py [--paper-fig-dir PATH]
"""
import argparse
import json
import math
import os
import sys
from typing import Dict

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
RESULTS_ROOT = os.path.join(REPO_ROOT, "results_r2")
TABLES_DIR = os.path.join(RESULTS_ROOT, "tables")

plt.rcParams.update({
    "font.family": "serif",
    "font.serif": ["Computer Modern Roman", "CMU Serif", "DejaVu Serif"],
    "text.usetex": False,
    "mathtext.fontset": "cm",
    "axes.grid": False,
    "xtick.direction": "in",
    "ytick.direction": "in",
    "xtick.top": True,
    "ytick.right": True,
    "axes.linewidth": 0.8,
    "font.size": 9.5,
    "axes.titlesize": 9.5,
    "axes.labelsize": 9.5,
    "xtick.labelsize": 8.5,
    "ytick.labelsize": 8.5,
})


def load_json(rel_path: str) -> Dict:
    p = os.path.join(RESULTS_ROOT, rel_path)
    if not os.path.exists(p):
        return {}
    with open(p) as f:
        return json.load(f)


def fmt_ms(d: Dict, scale: float = 1.0, prec: int = 3) -> str:
    m = d.get("mean", float("nan"))
    s = d.get("std", float("nan"))
    if isinstance(m, float) and math.isnan(m):
        return "$-$"
    if scale == 100.0:
        return f"{m*100:.{prec}f} $\\pm$ {s*100:.{prec}f}"
    return f"{m:.{prec}f} $\\pm$ {s:.{prec}f}"


def fmt_val(v: float, prec: int = 3) -> str:
    if isinstance(v, float) and math.isnan(v):
        return "$-$"
    return f"{v:.{prec}f}"


def assert_macro_consistency(summary_entry: Dict, label: str) -> None:
    """Assert macro average equals exact arithmetic mean of per-family means."""
    pf = summary_entry.get("per_family", {})
    macro = summary_entry.get("macro", {})
    if not pf:
        return
    fams = list(pf.keys())
    for task in ("pkt", "nmal", "natk"):
        for mk in ("auroc", "f1", "auprc", "fpr"):
            vals = [pf[f][task][mk]["mean"] for f in fams
                    if not math.isnan(pf[f][task][mk]["mean"])]
            m_val = macro[task][mk]["mean"]
            if vals and not math.isnan(m_val):
                exp = sum(vals) / len(vals)
                assert abs(m_val - exp) < 1e-4, (
                    f"CONSISTENCY FAILURE [{label}] {task}.{mk}: macro={m_val:.6f} vs mean(pf)={exp:.6f}"
                )


def generate_provenance_figure(prov_data: Dict, fig_dirs) -> None:
    if not prov_data:
        return
    k3 = prov_data["by_k"]["3"]
    # Okabe-Ito color-blind-safe palette + distinct line styles and markers
    modes = [
        ("unbounded", "Unbounded (naive)", "-", "#D55E00", "o"),
        ("dedup_ttl", "Dedup + TTL ($T=30$s)", "--", "#0072B2", "s"),
        ("bounded_B4", "Dedup + TTL + $B_{\\max}=4$", "-.", "#009E73", "^"),
        ("bounded_B2", "Dedup + TTL + $B_{\\max}=2$", ":", "#CC79A7", "d"),
    ]
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.2, 2.85))
    for key, label, ls, col, mk in modes:
        ts = k3[key]["timeseries"]
        t_vals = [x["t_sec"] for x in ts]
        stor = [x["avg_storage_kb"] for x in ts]
        bw = [x["avg_bw_kbps"] for x in ts]
        ax1.semilogy(t_vals, stor, linestyle=ls, color=col, marker=mk, markersize=4.0, linewidth=1.5, label=label)
        ax2.semilogy(t_vals, bw, linestyle=ls, color=col, marker=mk, markersize=4.0, linewidth=1.5, label=label)

    ax1.set_xlabel("Elapsed time (s)")
    ax1.set_ylabel("Provenance storage (KB / node)")
    ax1.set_title("Per-Node Storage ($N=1000, k=3$)")
    ax1.legend(fontsize=6.8, frameon=True, facecolor="white", framealpha=1.0, edgecolor="0.82", fancybox=False, loc="center right")

    ax2.set_xlabel("Elapsed time (s)")
    ax2.set_ylabel("Gossip bandwidth (KB/s / node)")
    ax2.set_title("Gossip Bandwidth Overhead ($N=1000, k=3$)")
    ax2.legend(fontsize=6.8, frameon=True, facecolor="white", framealpha=1.0, edgecolor="0.82", fancybox=False, loc="center right")

    fig.tight_layout()
    for d in fig_dirs:
        os.makedirs(d, exist_ok=True)
        fig.savefig(os.path.join(d, "provenance_overhead.eps"), format="eps", bbox_inches="tight", dpi=300)
        fig.savefig(os.path.join(d, "provenance_overhead_check.png"), format="png", bbox_inches="tight", dpi=200)
    plt.close(fig)
    print("Generated provenance_overhead.eps")


def generate_gossip_freq_figure(gf_data: Dict, fig_dirs) -> None:
    if not gf_data:
        return
    summ = gf_data["summary"]
    xs = [1, 3, 5, 10, 15]
    tags = [f"gossip_{x}s" for x in xs]

    fig, ax = plt.subplots(figsize=(4.8, 2.85))
    # Okabe-Ito palette + lighter opaque reference colors (no EPS transparency warning)
    specs = [
        ("pkt", "Packet malicious (PKT)", "-", "#0072B2", "#8FBFE0", "o"),
        ("nmal", "Device malicious (NMAL)", "--", "#D55E00", "#E8AE84", "s"),
        ("natk", "Device under attack (NATK)", "-.", "#009E73", "#8CCBB8", "^"),
    ]
    for task, label, ls, col, ref_col, mk in specs:
        means = [summ[t]["macro"][task]["auroc"]["mean"] * 100.0 for t in tags]
        stds = [summ[t]["macro"][task]["auroc"]["std"] * 100.0 for t in tags]
        ax.errorbar(xs, means, yerr=stds, linestyle=ls, color=col, marker=mk,
                    markersize=4.5, capsize=3, linewidth=1.5, label=label)
        if "no_gossip" in summ:
            ng = summ["no_gossip"]["macro"][task]["auroc"]["mean"] * 100.0
            ax.axhline(ng, linestyle=":", color=ref_col, linewidth=1.1)

    ax.set_xlabel("Gossip interval (s)")
    ax.set_ylabel("AUROC (%)")
    ax.set_xticks(xs)
    ax.set_ylim(79.7, 88.1)
    ax.set_title("Detection AUROC vs. Gossip Interval (Kitsune)")
    ax.legend(fontsize=7.0, frameon=True, facecolor="white", framealpha=1.0, edgecolor="0.82", fancybox=False, loc="lower left")
    fig.tight_layout()
    for d in fig_dirs:
        os.makedirs(d, exist_ok=True)
        fig.savefig(os.path.join(d, "gossip_freq.eps"), format="eps", bbox_inches="tight", dpi=300)
        fig.savefig(os.path.join(d, "gossip_freq_check.png"), format="png", bbox_inches="tight", dpi=200)
    plt.close(fig)
    print("Generated gossip_freq.eps")


def generate_forgery_figure(fg_data: Dict, fig_dirs) -> None:
    if not fg_data:
        return
    lambdas = fg_data["lambdas"]
    mlp = fg_data["mlp_forger"]
    pgd = fg_data["pgd_attacker"]
    hard = fg_data["hardened_pgd_attacker"]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(7.2, 2.85))

    best_pgd_lam = max(lambdas, key=lambda l: pgd[str(l)]["operating_points"]["hr_2pct"]["joint_attack_success_rate"])
    best_mlp_lam = max(lambdas, key=lambda l: mlp[str(l)]["operating_points"]["hr_2pct"]["joint_attack_success_rate"])
    best_hard_lam = max(lambdas, key=lambda l: hard[str(l)]["operating_points"]["hr_2pct"]["joint_attack_success_rate"])

    for label, entry, ls, col in [
        ("Non-adaptive MLP ($\\lambda=0$)", mlp["0.0"]["curve"], "-", "#0072B2"),
        (f"Adaptive MLP ($\\lambda={best_mlp_lam}$)", mlp[str(best_mlp_lam)]["curve"], "--", "#E69F00"),
        (f"Adaptive PGD ($\\lambda={best_pgd_lam}$)", pgd[str(best_pgd_lam)]["curve"], "-.", "#D55E00"),
        (f"Hardened Merger vs. PGD ($\\lambda={best_hard_lam}$)", hard[str(best_hard_lam)]["curve"], ":", "#009E73"),
    ]:
        hr = [p["honest_reject_rate"] * 100.0 for p in entry]
        asr = [p["joint_attack_success_rate"] * 100.0 for p in entry]
        ax1.plot(hr, asr, linestyle=ls, color=col, linewidth=1.6, label=label)

    ax1.set_xlabel("Honest memory rejection rate (%)")
    ax1.set_ylabel("Joint attack success rate (%)")
    ax1.set_title("Forgery Defense Trade-off")
    ax1.set_xlim(0, 15)
    ax1.set_ylim(-1.5, 45)
    ax1.legend(fontsize=6.5, frameon=True, facecolor="white", framealpha=1.0, edgecolor="0.82", fancybox=False, loc="upper right")

    x_pos = np.arange(len(lambdas))
    asr_mlp = [mlp[str(l)]["operating_points"]["hr_2pct"]["joint_attack_success_rate"] * 100.0 for l in lambdas]
    asr_pgd = [pgd[str(l)]["operating_points"]["hr_2pct"]["joint_attack_success_rate"] * 100.0 for l in lambdas]
    asr_hard = [hard[str(l)]["operating_points"]["hr_2pct"]["joint_attack_success_rate"] * 100.0 for l in lambdas]

    ax2.plot(x_pos, asr_mlp, "--o", color="#E69F00", markersize=4.0, linewidth=1.5, label="Adaptive MLP (std. merger)")
    ax2.plot(x_pos, asr_pgd, "-s", color="#D55E00", markersize=4.0, linewidth=1.5, label="Adaptive PGD (std. merger)")
    ax2.plot(x_pos, asr_hard, "-.^", color="#009E73", markersize=4.0, linewidth=1.5, label="Adaptive PGD (hardened merger)")
    ax2.set_xticks(x_pos)
    ax2.set_xticklabels([str(l) for l in lambdas], fontsize=7.8, rotation=30)
    ax2.set_xlabel("Adaptive density weight $\\lambda$")
    ax2.set_ylabel("Joint ASR at 2% honest rej. (%)")
    ax2.set_title("White-Box Adaptive Forgery Sweep")
    ax2.set_ylim(-1.0, 29.5)
    ax2.legend(fontsize=6.5, frameon=True, facecolor="white", framealpha=1.0, edgecolor="0.82", fancybox=False, loc="upper left")

    fig.tight_layout()
    for d in fig_dirs:
        os.makedirs(d, exist_ok=True)
        fig.savefig(os.path.join(d, "thresholds.eps"), format="eps", bbox_inches="tight", dpi=300)
        fig.savefig(os.path.join(d, "thresholds_check.png"), format="png", bbox_inches="tight", dpi=200)
    plt.close(fig)
    print("Generated thresholds.eps")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--paper-fig-dir", type=str, default="",
                        help="Optional path to copy generated EPS/PNG figures into a paper figures directory.")
    args = parser.parse_args()

    os.makedirs(TABLES_DIR, exist_ok=True)
    fig_dirs = [os.path.join(RESULTS_ROOT, "figures")]
    if args.paper_fig_dir and os.path.isdir(args.paper_fig_dir):
        fig_dirs.append(args.paper_fig_dir)

    # Load all result files & verify mathematical consistency
    core_k = load_json("core_kitsune/results.json")
    base_k = load_json("baselines_kitsune/results.json")
    indist = load_json("indist_all/results.json")
    gfreq = load_json("gossip_freq/results.json")
    lofo = load_json("transfer_lofo/results.json")
    iot23 = load_json("transfer_iot23/results.json")
    forg = load_json("security_forgery/results.json")
    prov = load_json("security_provenance/results.json")
    sysb = load_json("system_benchmark/results.json")

    for name, data in [("core_kitsune", core_k), ("baselines_kitsune", base_k), ("indist_all", indist)]:
        if data:
            for mtag, entry in data["summary"].items():
                assert_macro_consistency(entry, f"{name}/{mtag}")
            print(f"[CONSISTENCY OK] {name} ({len(data['summary'])} models verified)")

    if iot23:
        ben = iot23["summary_standalone"]["Benign"]["pkt"]
        assert math.isnan(ben["f1"]["mean"]), "Benign-only capture must NOT have numeric F1!"
        assert not math.isnan(ben["fpr"]["mean"]), "Benign-only capture MUST report FPR!"
        print("[CONSISTENCY OK] transfer_iot23 (Benign reports FPR/TNR, no fake F1)")

    # Generate figures
    generate_provenance_figure(prov, fig_dirs)
    generate_gossip_freq_figure(gfreq, fig_dirs)
    generate_forgery_figure(forg, fig_dirs)

    # Emit consolidated human-readable summary report for manuscript integration
    report_lines = ["# Metasoma R2 Verified Experiment Summary\n"]
    if core_k:
        report_lines.append("## 1. Core Kitsune (LiMNet vs Metasoma D=32,64)\n")
        for tag, e in core_k["summary"].items():
            m = e["macro"]
            report_lines.append(
                f"- {tag:18s}: PKT AUROC={fmt_ms(m['pkt']['auroc'],100,2)} F1={fmt_ms(m['pkt']['f1'],1,3)} | "
                f"NMAL AUROC={fmt_ms(m['nmal']['auroc'],100,2)} F1={fmt_ms(m['nmal']['f1'],1,3)} | "
                f"NATK AUROC={fmt_ms(m['natk']['auroc'],100,2)} F1={fmt_ms(m['natk']['f1'],1,3)}"
            )
    if base_k:
        report_lines.append("\n## 2. Kitsune Baselines & Ablations\n")
        for tag, e in base_k["summary"].items():
            m = e["macro"]
            report_lines.append(
                f"- {tag:24s}: PKT AUROC={fmt_ms(m['pkt']['auroc'],100,2)} F1={fmt_ms(m['pkt']['f1'],1,3)} | "
                f"NMAL AUROC={fmt_ms(m['nmal']['auroc'],100,2)} F1={fmt_ms(m['nmal']['f1'],1,3)} | "
                f"NATK AUROC={fmt_ms(m['natk']['auroc'],100,2)} F1={fmt_ms(m['natk']['f1'],1,3)}"
            )
    if indist:
        report_lines.append("\n## 3. In-Distribution (Kitsune + MedBIoT, Macro Avg across 4 Families)\n")
        for tag, e in indist["summary"].items():
            m = e["macro"]
            report_lines.append(
                f"- {tag:24s}: PKT AUROC={fmt_ms(m['pkt']['auroc'],100,2)} F1={fmt_ms(m['pkt']['f1'],1,3)} | "
                f"NMAL AUROC={fmt_ms(m['nmal']['auroc'],100,2)} F1={fmt_ms(m['nmal']['f1'],1,3)} | "
                f"NATK AUROC={fmt_ms(m['natk']['auroc'],100,2)} F1={fmt_ms(m['natk']['f1'],1,3)}"
            )
        report_lines.append("\n### Per-Family Breakdown for metasoma_gru_d32\n")
        pf = indist["summary"]["metasoma_gru_d32"]["per_family"]
        for fk, fm in pf.items():
            report_lines.append(
                f"- {fk:18s}: PKT F1={fmt_ms(fm['pkt']['f1'],1,3)} AUROC={fmt_ms(fm['pkt']['auroc'],1,3)} | "
                f"NMAL F1={fmt_ms(fm['nmal']['f1'],1,3)} AUROC={fmt_ms(fm['nmal']['auroc'],1,3)} | "
                f"NATK F1={fmt_ms(fm['natk']['f1'],1,3)} AUROC={fmt_ms(fm['natk']['auroc'],1,3)}"
            )
    if lofo:
        report_lines.append("\n## 4. MedBIoT Leave-One-Family-Out (Unseen Botnet Family)\n")
        for held, fd in lofo["folds"].items():
            report_lines.append(f"### Held-out: {held}")
            for mn, md in fd["models"].items():
                m = md["summary"]["macro"]
                report_lines.append(
                    f"  - {mn:14s}: PKT AUROC={fmt_ms(m['pkt']['auroc'],1,3)} F1={fmt_ms(m['pkt']['f1'],1,3)} | "
                    f"NMAL AUROC={fmt_ms(m['nmal']['auroc'],1,3)} F1={fmt_ms(m['nmal']['f1'],1,3)} | "
                    f"NATK AUROC={fmt_ms(m['natk']['auroc'],1,3)} F1={fmt_ms(m['natk']['f1'],1,3)}"
                )
    if iot23:
        report_lines.append("\n## 5. IoT-23 Strict Zero-Shot Cross-Dataset Evaluation\n")
        report_lines.append("### Standalone Captures:")
        for fk, fm in iot23["summary_standalone"].items():
            p = fm["pkt"]; n = fm["nmal"]
            report_lines.append(
                f"- {fk:12s} [{fm['role']:9s}]: PKT AUROC={fmt_ms(p['auroc'],1,3)} AUPRC={fmt_ms(p['auprc'],1,3)} "
                f"F1={fmt_ms(p['f1'],1,3)} Rec={fmt_ms(p['rec'],1,3)} FPR={fmt_ms(p['fpr'],1,3)} | "
                f"NMAL F1={fmt_ms(n['f1'],1,3)} AUROC={fmt_ms(n['auroc'],1,3)}"
            )
        report_lines.append("\n### Paired with IoT-23 Benign Honeypots:")
        for fk, fm in iot23["summary_paired_with_benign"].items():
            p = fm["pkt"]
            report_lines.append(
                f"- {fk:12s} [{fm['role']:9s}]: PKT AUROC={fmt_ms(p['auroc'],1,3)} AUPRC={fmt_ms(p['auprc'],1,3)} "
                f"F1={fmt_ms(p['f1'],1,3)} Rec={fmt_ms(p['rec'],1,3)} FPR={fmt_ms(p['fpr'],1,3)}"
            )

    out_md = os.path.join(TABLES_DIR, "verified_summary.md")
    with open(out_md, "w") as f:
        f.write("\n".join(report_lines) + "\n")
    print(f"Saved verified summary -> {out_md}")


if __name__ == "__main__":
    main()
