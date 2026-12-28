# Metasoma: Decentralized and Collaborative Early-Stage Detection of IoT Botnets

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25729655.svg)](https://doi.org/10.5281/zenodo.25729655)

**Metasoma** is a decentralized, collaborative inference architecture for supervised early-stage IoT botnet detection. Each device runs a local dynamic graph memory network, updates embeddings from its own observed packet headers, and periodically gossips compact embeddings to overlay peers. A jointly trained GRU memory merger fuses local and gossiped embeddings without any central observer or coordinator.

> Ahmed Lekssays, Lodovico Giaretta, Barbara Carminati, Elena Ferrari, Šarūnas Girdzijauskas  
> Qatar Computing Research Institute · RISE Research Institutes of Sweden · Università degli Studi dell'Insubria · KTH Royal Institute of Technology

This repository contains the strictly chronological, leakage-free evaluation pipeline (`v2.0-tops-r2`), configuration file, automated leakage tests, archived multi-seed JSON outputs, execution logs, embedded benchmark harness, and deterministic table/figure generator accompanying our ACM TOPS revision. Release `v2.0-tops-r2` is archived on Zenodo under DOI [10.5281/zenodo.25729655](https://doi.org/10.5281/zenodo.25729655).

---

## Quickstart: artifact verification (no raw datasets required, < 2 minutes)

All archived multi-seed result JSONs, execution logs, trained checkpoints, and TorchScript exports are included under `results_r2/`. Reviewers can verify all leakage-prevention tests, mathematical table consistency assertions, publication figures, and runtime benchmarks directly from a fresh clone or Zenodo ZIP without downloading raw datasets:

```bash
pip install -r requirements.txt

# 1. Run automated leakage-prevention and metric-consistency unit tests
pytest tests/test_no_leakage.py -v

# 2. Verify all mathematical consistency assertions across archived results_r2/*.json
#    and deterministically regenerate all summary tables and publication EPS/PNG figures
python scripts/generate_tables.py

# 3. Run the self-contained single-thread CPU / Raspberry Pi 2B benchmark (short smoke test)
python benchmarks/pi_benchmark.py --d-feat 19 --runs 2 --duration 5.0 --peers 20 --rates 50,100
```

To re-run all training, transferability, and security experiments end to end from the raw datasets, follow the **Datasets** and **Reproducing all experiments** sections below.

---

## Repository structure

```text
metasoma/
├── configs/
│   └── default.yaml              # Single source of truth for all hyperparameters
├── training/
│   ├── leakage_free_data.py      # Chronological per-session 70/15/15 splitter, train-only scaler, RFC-1918 filter
│   ├── metrics.py                # Binary metrics, benign-only FPR/TNR handling, verified macro/pooled averaging
│   ├── models_r2.py              # Metasoma (GRU/Mean/Max/Local), LiMNet, Voting, Packet-Only MLP, 4-layer MADE MAF
│   ├── run_experiments.py        # Main leakage-free experiment runner (all 6 ML suites, multi-seed)
│   ├── security_eval.py          # White-box adaptive MLP/PGD forgery + adversarial merger hardening + bounded provenance
│   ├── train_v2.py               # Backward-compatible entry point delegating to run_experiments.py
│   └── preprocess_*.py           # Raw pcap / Zeek conn.log.labeled preprocessors
├── benchmarks/
│   ├── pi_benchmark.py           # Self-contained ARMv7 / single-thread CPU latency, throughput, BW, energy harness
│   └── README_PI.md              # Step-by-step Raspberry Pi 2 Model B reproduction instructions
├── tests/
│   └── test_no_leakage.py        # 10 automated pytest checks for split disjointness, scaler invariance, and metric consistency
├── scripts/
│   └── generate_tables.py        # Consistency verifier + deterministic EPS/PNG figure & summary generator
├── results_r2/                   # Archived per-seed JSON results, logs, figures, and verified_summary.md
├── inference/                    # C++ / LibTorch on-device inference prototype
├── gossip/                       # Go gossip protocol implementation
├── autopeering/                  # Go XOR-distance autopeering implementation
├── simulator/                    # 1,000-node overlay network simulator
└── requirements.txt
```

---

## Datasets

Three public IoT botnet datasets are used:

- **MedBIoT** (Guerra-Manzanares et al., ICISSP 2020): Bashlite, Mirai, Torii in an 83-device network (`data/raw/medbiot_csv/`).
- **Kitsune** (Mirsky et al., NDSS 2018): Mirai early infection in a 12-device network (`data/raw/kitsune_csv/`).
- **IoT-23** (García et al., CTU-Prague 2020): Zeek `conn.log.labeled` captures (`data/raw/iot23/`). Captures are strictly separated into five genuinely unseen families (`HideAndSeek`, `Hakai`, `Muhstik`, `Kenjiro`, `Trojan`), three cross-network known families (`Mirai`, `Gafgyt`, `Torii`), and benign-only honeypots (`CTU-Honeypot-Capture-4-1`, `5-1`).

---

## Environment setup and automated leakage tests

Python 3.10+ and PyTorch 2.0+ are recommended (CUDA GPU optional for training, single-thread CPU supported for benchmarking).

```bash
pip install -r requirements.txt
pytest tests/test_no_leakage.py -v
```

`tests/test_no_leakage.py` enforces ten invariants (six dataset-free checks that run immediately on a fresh clone plus four checks on the raw CSV datasets when present):
1. Strict chronological 70/15/15 split disjointness on Kitsune, MedBIoT-Bashlite, and MedBIoT-Torii (zero packet overlap across train, val, and test).
2. Strictly non-overlapping validation and test windows (`window_size=5000`, `eval_stride=5000`).
3. Train-only `FeatureScaler` invariance to arbitrary mutations of validation/test data.
4. Strict RFC-1918 private IP identification excluding reserved Class E (`240.0.0.0/4`) scan targets.
5. Undefined F1/AUROC (`NaN`) with valid FPR/TNR on single-class benign captures.
6. Exact arithmetic consistency between per-family means and unweighted macro averages.
7. Numerical equivalence (`< 1e-5`) between compact batched TBPTT and single-window forward passes.

---

## Single source of truth hyperparameters (`configs/default.yaml`)

| Parameter | Value | Description |
| :--- | :--- | :--- |
| Memory dimension $D$ | 32, 64 (default 32) | Per-device GRU hidden size |
| Packet feature dimension $d_{\text{feat}}$ | 19 | Train-only quantile-scaled header features + top-16 protocol vocab |
| Split ratios | 70% / 15% / 15% | Chronological per-session split before windowing |
| Window size | 5,000 packets | Sequence length |
| Training stride / Eval stride | 500 / 5,000 | Overlapping windows in train only; non-overlapping in val/test |
| TBPTT chunk interval | 50 packets | Truncation step size |
| Gossip interval | 5 s (sweep: 1, 3, 5, 10, 15 s) | Period between peer gossip rounds |
| Memories per gossip round | 8 | Cap on shared embeddings per round |
| Optimizer / LR / Epochs | Adam / 0.005 / 10 | Gradient norm clip 1.0, batch size 32 windows |
| Random seeds | 42, 123, 456 | All ML results report mean ± std across 3 seeds |
| Salt rotation period $T$ | 30 s | Autopeering salt rotation and provenance TTL |

---

## Reproducing all experiments

```bash
# 1. Core Kitsune & 11-model baselines/ablations (Table 3)
python training/run_experiments.py core_kitsune --gpu 0 --seeds 42,123,456
python training/run_experiments.py baselines_kitsune --gpu 0 --seeds 42,123,456

# 2. Multi-dataset in-distribution holdout: Kitsune + MedBIoT (Table 4)
python training/run_experiments.py indist_all --gpu 0 --seeds 42,123,456

# 3. MedBIoT Leave-One-Family-Out unseen-family transfer (Table 5)
python training/run_experiments.py transfer_lofo --gpu 0 --seeds 42,123,456

# 4. Strict zero-shot cross-dataset transfer to IoT-23 (Table 7)
python training/run_experiments.py transfer_iot23 --gpu 0 --seeds 42,123,456

# 5. Gossip frequency sweep on Kitsune (Figure 6)
python training/run_experiments.py gossip_freq --gpu 0 --seeds 42,123,456

# 6. White-box adaptive forgery + adversarial merger hardening + bounded provenance (Tables 8-9, Figures 7 & 10)
python training/security_eval.py all --gpu 0

# 7. Single-thread CPU / Raspberry Pi 2B benchmark (Table 10)
python benchmarks/pi_benchmark.py --d-feat 19 --runs 5 --duration 10.0 --peers 20 --rates 50,100,250,500

# 8. Verify consistency assertions and regenerate tables + publication EPS figures
python scripts/generate_tables.py
```

---

## Verified leakage-free results (3 seeds, mean ± std)

### Kitsune single-network baselines and ablations (Table 3)

| Model | Paradigm | PKT AUROC (%) | PKT F1 | NMAL AUROC (%) | NMAL F1 | NATK AUROC (%) | NATK F1 |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| LiMNet ($D=32$) | Centralized | 95.14 ± 2.75 | 0.873 ± 0.053 | 82.77 ± 1.19 | 0.645 ± 0.025 | 94.34 ± 2.69 | 0.837 ± 0.044 |
| LiMNet ($D=64$) | Centralized | 97.04 ± 1.38 | 0.919 ± 0.009 | 94.47 ± 0.90 | 0.844 ± 0.021 | 96.47 ± 1.26 | 0.867 ± 0.022 |
| Packet-Only MLP | Local | 66.34 ± 0.04 | 0.633 ± 0.000 | 74.35 ± 0.13 | 0.547 ± 0.000 | 72.13 ± 0.07 | 0.610 ± 0.000 |
| Packet-Only RF | Local | 66.73 ± 0.01 | 0.633 ± 0.000 | 76.53 ± 0.01 | 0.556 ± 0.001 | 75.03 ± 0.17 | 0.630 ± 0.000 |
| FedAvg Local ($D=32$) | Federated (9.22 MB) | 69.95 ± 3.62 | 0.644 ± 0.015 | 75.35 ± 2.33 | 0.560 ± 0.012 | 68.89 ± 9.38 | 0.620 ± 0.026 |
| Local-Only ($D=32$) | Local GRL | 81.92 ± 1.21 | 0.699 ± 0.012 | 80.28 ± 2.06 | 0.582 ± 0.013 | 84.83 ± 0.86 | 0.734 ± 0.012 |
| Metasoma-Mean ($D=32$) | Gossip (mean) | 80.89 ± 1.74 | 0.697 ± 0.016 | 80.86 ± 1.69 | 0.584 ± 0.009 | 83.81 ± 1.15 | 0.728 ± 0.021 |
| Metasoma-Max ($D=32$) | Gossip (max) | 80.85 ± 1.59 | 0.700 ± 0.010 | 80.68 ± 1.98 | 0.580 ± 0.011 | 83.56 ± 0.97 | 0.725 ± 0.018 |
| Decent. Voting ($D=32$) | Gossip (scores) | 82.41 ± 1.07 | 0.705 ± 0.006 | 80.42 ± 1.90 | 0.576 ± 0.014 | 85.00 ± 0.74 | 0.739 ± 0.011 |
| **Metasoma-GRU ($D=32$)** | Gossip (GRU) | 83.70 ± 0.44 | 0.714 ± 0.003 | 83.52 ± 1.32 | 0.604 ± 0.011 | 86.53 ± 0.82 | **0.746 ± 0.002** |
| **Metasoma-GRU ($D=64$)** | Gossip (GRU) | **84.18 ± 0.59** | **0.719 ± 0.005** | **85.43 ± 0.25** | **0.624 ± 0.001** | **87.21 ± 1.08** | 0.741 ± 0.003 |

### Multi-dataset in-distribution holdout for Metasoma-GRU ($D=32$, Table 4)

| Family | PKT F1 | PKT AUROC | NMAL F1 | NMAL AUROC | NATK F1 | NATK AUROC |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| Kitsune-Mirai | 0.580 ± 0.022 | 0.726 ± 0.011 | 0.550 ± 0.014 | 0.751 ± 0.022 | 0.577 ± 0.039 | 0.755 ± 0.013 |
| MedBIoT-Bashlite | 0.836 ± 0.013 | 0.836 ± 0.008 | 0.813 ± 0.010 | 0.887 ± 0.006 | 0.794 ± 0.008 | 0.889 ± 0.006 |
| MedBIoT-Mirai | 0.933 ± 0.004 | 0.994 ± 0.001 | 0.846 ± 0.003 | 0.894 ± 0.013 | 0.852 ± 0.004 | 0.942 ± 0.002 |
| MedBIoT-Torii | 0.825 ± 0.006 | 0.809 ± 0.011 | 0.779 ± 0.003 | 0.906 ± 0.027 | 0.709 ± 0.005 | 0.936 ± 0.020 |
| **Macro avg. (exact mean)** | **0.793 ± 0.007** | **0.841 ± 0.006** | **0.747 ± 0.003** | **0.860 ± 0.011** | **0.733 ± 0.009** | **0.880 ± 0.004** |
| Pooled avg. (concatenated) | 0.840 ± 0.008 | 0.894 ± 0.002 | 0.787 ± 0.003 | 0.882 ± 0.009 | 0.774 ± 0.004 | 0.888 ± 0.012 |

### Security and system overhead highlights

- **White-box adaptive forgery (Table 8):** Non-adaptive MLP/PGD ($\lambda=0$) yields 0.00% Joint ASR at 2% honest rejection; adaptive MLP stays $\le 1.27\%$; per-sample 200-step adaptive PGD exposes 18.69% Joint ASR on the standard merger ($\lambda=0.01$), which adversarial sticky-merger hardening reduces to **0.91%** ($\lambda=0.01$) and **0.00%** ($\lambda \ge 0.1$).
- **Bounded cryptographic provenance (Table 9):** At $N=1{,}000, k=3, T=30\text{s}$ over 300 s, deduplication + TTL + $B_{\max}=4$ holds storage flat at **7.41 KB/node** (vs. 798.01 KB unbounded, $>107\times$ reduction) and steady-state bandwidth at **0.238 KB/s** (vs. 3.177 KB/s).
- **Single-thread CPU benchmark (Table 10):** 0.060 ms mean packet pipeline (p99 0.110 ms), 0.027 ms 8-memory GRU merge, 0.229 ms 8-memory MAF check, 0.157 ms dual Ed25519 verification, 109.04 KB core TorchScript size (483.29 KB with MAF), and 3.24%–10.11% single-core CPU across 50–500 pkt/s ($R=5$ trials).

Full per-seed numbers for MedBIoT LOFO and IoT-23 cross-dataset evaluation are archived in `results_r2/tables/verified_summary.md` and the corresponding `results_r2/*/results.json` files.

---

## Citation

```bibtex
@article{lekssays2026metasoma,
  title   = {Metasoma: Decentralized and Collaborative Early-Stage Detection of {IoT} Botnets},
  author  = {Lekssays, Ahmed and Giaretta, Lodovico and Carminati, Barbara and Ferrari, Elena and Girdzijauskas, {\v{S}}ar{\={u}}nas},
  journal = {ACM Transactions on Privacy and Security (TOPS)},
  year    = {2026}
}
```
