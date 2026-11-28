# Metasoma R2 Verified Experiment Summary

## 1. Core Kitsune (LiMNet vs Metasoma D=32,64)

- limnet_d32        : PKT AUROC=95.14 $\pm$ 2.75 F1=0.873 $\pm$ 0.053 | NMAL AUROC=82.77 $\pm$ 1.19 F1=0.645 $\pm$ 0.025 | NATK AUROC=94.34 $\pm$ 2.69 F1=0.837 $\pm$ 0.044
- metasoma_gru_d32  : PKT AUROC=83.70 $\pm$ 0.44 F1=0.714 $\pm$ 0.003 | NMAL AUROC=83.52 $\pm$ 1.32 F1=0.604 $\pm$ 0.011 | NATK AUROC=86.53 $\pm$ 0.82 F1=0.746 $\pm$ 0.002
- limnet_d64        : PKT AUROC=97.04 $\pm$ 1.38 F1=0.919 $\pm$ 0.009 | NMAL AUROC=94.47 $\pm$ 0.90 F1=0.844 $\pm$ 0.021 | NATK AUROC=96.47 $\pm$ 1.26 F1=0.867 $\pm$ 0.022
- metasoma_gru_d64  : PKT AUROC=84.18 $\pm$ 0.59 F1=0.719 $\pm$ 0.005 | NMAL AUROC=85.43 $\pm$ 0.25 F1=0.624 $\pm$ 0.001 | NATK AUROC=87.21 $\pm$ 1.08 F1=0.741 $\pm$ 0.003

## 2. Kitsune Baselines & Ablations

- packet_only_mlp         : PKT AUROC=66.34 $\pm$ 0.04 F1=0.633 $\pm$ 0.000 | NMAL AUROC=74.35 $\pm$ 0.13 F1=0.547 $\pm$ 0.000 | NATK AUROC=72.13 $\pm$ 0.07 F1=0.610 $\pm$ 0.000
- local_only_d32          : PKT AUROC=81.92 $\pm$ 1.21 F1=0.699 $\pm$ 0.012 | NMAL AUROC=80.28 $\pm$ 2.06 F1=0.582 $\pm$ 0.013 | NATK AUROC=84.83 $\pm$ 0.86 F1=0.734 $\pm$ 0.012
- metasoma_mean_d32       : PKT AUROC=80.89 $\pm$ 1.74 F1=0.697 $\pm$ 0.016 | NMAL AUROC=80.86 $\pm$ 1.69 F1=0.584 $\pm$ 0.009 | NATK AUROC=83.81 $\pm$ 1.15 F1=0.728 $\pm$ 0.021
- metasoma_max_d32        : PKT AUROC=80.85 $\pm$ 1.59 F1=0.700 $\pm$ 0.010 | NMAL AUROC=80.68 $\pm$ 1.98 F1=0.580 $\pm$ 0.011 | NATK AUROC=83.56 $\pm$ 0.97 F1=0.725 $\pm$ 0.018
- decentralized_voting_d32: PKT AUROC=82.41 $\pm$ 1.07 F1=0.705 $\pm$ 0.006 | NMAL AUROC=80.42 $\pm$ 1.90 F1=0.576 $\pm$ 0.014 | NATK AUROC=85.00 $\pm$ 0.74 F1=0.739 $\pm$ 0.011
- metasoma_gru_d32        : PKT AUROC=83.70 $\pm$ 0.44 F1=0.714 $\pm$ 0.003 | NMAL AUROC=83.52 $\pm$ 1.32 F1=0.604 $\pm$ 0.011 | NATK AUROC=86.53 $\pm$ 0.82 F1=0.746 $\pm$ 0.002
- metasoma_gru_d64        : PKT AUROC=84.18 $\pm$ 0.59 F1=0.719 $\pm$ 0.005 | NMAL AUROC=85.43 $\pm$ 0.25 F1=0.624 $\pm$ 0.001 | NATK AUROC=87.21 $\pm$ 1.08 F1=0.741 $\pm$ 0.003
- limnet_d32              : PKT AUROC=95.14 $\pm$ 2.75 F1=0.873 $\pm$ 0.053 | NMAL AUROC=82.77 $\pm$ 1.19 F1=0.645 $\pm$ 0.025 | NATK AUROC=94.34 $\pm$ 2.69 F1=0.837 $\pm$ 0.044
- limnet_d64              : PKT AUROC=97.04 $\pm$ 1.38 F1=0.919 $\pm$ 0.009 | NMAL AUROC=94.47 $\pm$ 0.90 F1=0.844 $\pm$ 0.021 | NATK AUROC=96.47 $\pm$ 1.26 F1=0.867 $\pm$ 0.022
- packet_only_rf          : PKT AUROC=66.73 $\pm$ 0.01 F1=0.633 $\pm$ 0.000 | NMAL AUROC=76.53 $\pm$ 0.01 F1=0.556 $\pm$ 0.001 | NATK AUROC=75.03 $\pm$ 0.17 F1=0.630 $\pm$ 0.000
- fedavg_local_d32        : PKT AUROC=69.95 $\pm$ 3.62 F1=0.644 $\pm$ 0.015 | NMAL AUROC=75.35 $\pm$ 2.33 F1=0.560 $\pm$ 0.012 | NATK AUROC=68.89 $\pm$ 9.38 F1=0.620 $\pm$ 0.026

## 3. In-Distribution (Kitsune + MedBIoT, Macro Avg across 4 Families)

- packet_only_mlp         : PKT AUROC=82.09 $\pm$ 1.47 F1=0.725 $\pm$ 0.000 | NMAL AUROC=76.93 $\pm$ 1.31 F1=0.634 $\pm$ 0.006 | NATK AUROC=83.18 $\pm$ 1.96 F1=0.609 $\pm$ 0.003
- local_only_d32          : PKT AUROC=88.32 $\pm$ 1.50 F1=0.807 $\pm$ 0.005 | NMAL AUROC=85.36 $\pm$ 0.44 F1=0.728 $\pm$ 0.004 | NATK AUROC=89.02 $\pm$ 0.95 F1=0.714 $\pm$ 0.031
- metasoma_mean_d32       : PKT AUROC=87.73 $\pm$ 1.97 F1=0.816 $\pm$ 0.006 | NMAL AUROC=84.94 $\pm$ 1.57 F1=0.721 $\pm$ 0.020 | NATK AUROC=88.88 $\pm$ 0.63 F1=0.728 $\pm$ 0.009
- metasoma_max_d32        : PKT AUROC=87.69 $\pm$ 2.02 F1=0.816 $\pm$ 0.003 | NMAL AUROC=85.52 $\pm$ 0.86 F1=0.734 $\pm$ 0.008 | NATK AUROC=89.08 $\pm$ 0.80 F1=0.734 $\pm$ 0.008
- decentralized_voting_d32: PKT AUROC=88.13 $\pm$ 1.32 F1=0.817 $\pm$ 0.018 | NMAL AUROC=85.05 $\pm$ 1.44 F1=0.724 $\pm$ 0.019 | NATK AUROC=89.48 $\pm$ 1.04 F1=0.717 $\pm$ 0.019
- metasoma_gru_d32        : PKT AUROC=84.11 $\pm$ 0.55 F1=0.793 $\pm$ 0.007 | NMAL AUROC=85.95 $\pm$ 1.07 F1=0.747 $\pm$ 0.003 | NATK AUROC=88.03 $\pm$ 0.44 F1=0.733 $\pm$ 0.009
- metasoma_gru_d64        : PKT AUROC=85.59 $\pm$ 2.28 F1=0.792 $\pm$ 0.015 | NMAL AUROC=87.08 $\pm$ 1.17 F1=0.726 $\pm$ 0.018 | NATK AUROC=88.70 $\pm$ 1.36 F1=0.730 $\pm$ 0.009
- limnet_d32              : PKT AUROC=88.01 $\pm$ 2.45 F1=0.823 $\pm$ 0.015 | NMAL AUROC=87.13 $\pm$ 1.64 F1=0.753 $\pm$ 0.018 | NATK AUROC=90.43 $\pm$ 0.38 F1=0.770 $\pm$ 0.014
- limnet_d64              : PKT AUROC=89.67 $\pm$ 1.96 F1=0.864 $\pm$ 0.019 | NMAL AUROC=90.03 $\pm$ 1.03 F1=0.784 $\pm$ 0.012 | NATK AUROC=93.59 $\pm$ 1.18 F1=0.821 $\pm$ 0.014
- packet_only_rf          : PKT AUROC=86.63 $\pm$ 0.03 F1=0.725 $\pm$ 0.010 | NMAL AUROC=83.39 $\pm$ 0.17 F1=0.659 $\pm$ 0.000 | NATK AUROC=87.99 $\pm$ 0.01 F1=0.646 $\pm$ 0.020
- fedavg_local_d32        : PKT AUROC=82.76 $\pm$ 3.83 F1=0.794 $\pm$ 0.004 | NMAL AUROC=73.90 $\pm$ 5.57 F1=0.619 $\pm$ 0.043 | NATK AUROC=77.93 $\pm$ 7.17 F1=0.616 $\pm$ 0.061

### Per-Family Breakdown for metasoma_gru_d32

- kitsune_mirai     : PKT F1=0.580 $\pm$ 0.022 AUROC=0.726 $\pm$ 0.011 | NMAL F1=0.550 $\pm$ 0.014 AUROC=0.751 $\pm$ 0.022 | NATK F1=0.577 $\pm$ 0.039 AUROC=0.755 $\pm$ 0.013
- medbiot_bashlite  : PKT F1=0.836 $\pm$ 0.013 AUROC=0.836 $\pm$ 0.008 | NMAL F1=0.813 $\pm$ 0.010 AUROC=0.887 $\pm$ 0.006 | NATK F1=0.794 $\pm$ 0.008 AUROC=0.889 $\pm$ 0.006
- medbiot_mirai     : PKT F1=0.933 $\pm$ 0.004 AUROC=0.994 $\pm$ 0.001 | NMAL F1=0.846 $\pm$ 0.003 AUROC=0.894 $\pm$ 0.013 | NATK F1=0.852 $\pm$ 0.004 AUROC=0.942 $\pm$ 0.002
- medbiot_torii     : PKT F1=0.825 $\pm$ 0.006 AUROC=0.809 $\pm$ 0.011 | NMAL F1=0.779 $\pm$ 0.003 AUROC=0.906 $\pm$ 0.027 | NATK F1=0.709 $\pm$ 0.005 AUROC=0.936 $\pm$ 0.020

## 4. MedBIoT Leave-One-Family-Out (Unseen Botnet Family)

### Held-out: medbiot_bashlite
  - metasoma_gru  : PKT AUROC=0.760 $\pm$ 0.019 F1=0.749 $\pm$ 0.011 | NMAL AUROC=0.812 $\pm$ 0.032 F1=0.708 $\pm$ 0.013 | NATK AUROC=0.771 $\pm$ 0.054 F1=0.329 $\pm$ 0.047
  - local_only    : PKT AUROC=0.812 $\pm$ 0.061 F1=0.548 $\pm$ 0.228 | NMAL AUROC=0.810 $\pm$ 0.052 F1=0.715 $\pm$ 0.067 | NATK AUROC=0.729 $\pm$ 0.033 F1=0.375 $\pm$ 0.011
  - limnet        : PKT AUROC=0.621 $\pm$ 0.052 F1=0.283 $\pm$ 0.055 | NMAL AUROC=0.839 $\pm$ 0.031 F1=0.724 $\pm$ 0.031 | NATK AUROC=0.743 $\pm$ 0.044 F1=0.314 $\pm$ 0.050
### Held-out: medbiot_mirai
  - metasoma_gru  : PKT AUROC=0.949 $\pm$ 0.016 F1=0.794 $\pm$ 0.042 | NMAL AUROC=0.648 $\pm$ 0.028 F1=0.560 $\pm$ 0.015 | NATK AUROC=0.831 $\pm$ 0.018 F1=0.570 $\pm$ 0.048
  - local_only    : PKT AUROC=0.944 $\pm$ 0.025 F1=0.798 $\pm$ 0.014 | NMAL AUROC=0.641 $\pm$ 0.004 F1=0.570 $\pm$ 0.023 | NATK AUROC=0.805 $\pm$ 0.044 F1=0.588 $\pm$ 0.023
  - limnet        : PKT AUROC=0.952 $\pm$ 0.028 F1=0.675 $\pm$ 0.136 | NMAL AUROC=0.488 $\pm$ 0.083 F1=0.518 $\pm$ 0.016 | NATK AUROC=0.665 $\pm$ 0.152 F1=0.489 $\pm$ 0.018
### Held-out: medbiot_torii
  - metasoma_gru  : PKT AUROC=0.555 $\pm$ 0.036 F1=0.497 $\pm$ 0.224 | NMAL AUROC=0.635 $\pm$ 0.048 F1=0.469 $\pm$ 0.107 | NATK AUROC=0.638 $\pm$ 0.093 F1=0.292 $\pm$ 0.140
  - local_only    : PKT AUROC=0.545 $\pm$ 0.074 F1=0.451 $\pm$ 0.254 | NMAL AUROC=0.728 $\pm$ 0.087 F1=0.583 $\pm$ 0.086 | NATK AUROC=0.706 $\pm$ 0.107 F1=0.349 $\pm$ 0.140
  - limnet        : PKT AUROC=0.467 $\pm$ 0.028 F1=0.180 $\pm$ 0.123 | NMAL AUROC=0.797 $\pm$ 0.028 F1=0.760 $\pm$ 0.050 | NATK AUROC=0.741 $\pm$ 0.050 F1=0.379 $\pm$ 0.257

## 5. IoT-23 Strict Zero-Shot Cross-Dataset Evaluation

### Standalone Captures:
- HideAndSeek  [Unseen   ]: PKT AUROC=0.627 $\pm$ 0.069 AUPRC=0.632 $\pm$ 0.040 F1=0.492 $\pm$ 0.152 Rec=0.521 $\pm$ 0.331 FPR=0.473 $\pm$ 0.333 | NMAL F1=0.996 $\pm$ 0.000 AUROC=0.999 $\pm$ 0.000
- Hakai        [Unseen   ]: PKT AUROC=0.898 $\pm$ 0.039 AUPRC=0.952 $\pm$ 0.013 F1=0.305 $\pm$ 0.419 Rec=0.336 $\pm$ 0.469 FPR=0.296 $\pm$ 0.394 | NMAL F1=0.994 $\pm$ 0.000 AUROC=0.998 $\pm$ 0.001
- Muhstik      [Unseen   ]: PKT AUROC=0.614 $\pm$ 0.076 AUPRC=0.978 $\pm$ 0.005 F1=0.658 $\pm$ 0.231 Rec=0.553 $\pm$ 0.314 FPR=0.518 $\pm$ 0.285 | NMAL F1=0.931 $\pm$ 0.000 AUROC=0.918 $\pm$ 0.007
- Kenjiro      [Unseen   ]: PKT AUROC=0.501 $\pm$ 0.014 AUPRC=0.974 $\pm$ 0.001 F1=0.726 $\pm$ 0.187 Rec=0.620 $\pm$ 0.270 FPR=0.628 $\pm$ 0.265 | NMAL F1=0.680 $\pm$ 0.000 AUROC=0.571 $\pm$ 0.042
- Trojan       [Unseen   ]: PKT AUROC=0.989 $\pm$ 0.009 AUPRC=0.345 $\pm$ 0.424 F1=0.094 $\pm$ 0.089 Rec=0.444 $\pm$ 0.416 FPR=0.009 $\pm$ 0.002 | NMAL F1=0.855 $\pm$ 0.051 AUROC=0.960 $\pm$ 0.055
- Mirai        [Cross-net]: PKT AUROC=0.507 $\pm$ 0.025 AUPRC=0.677 $\pm$ 0.013 F1=0.638 $\pm$ 0.122 Rec=0.635 $\pm$ 0.258 FPR=0.588 $\pm$ 0.286 | NMAL F1=0.673 $\pm$ 0.000 AUROC=0.574 $\pm$ 0.107
- Gafgyt       [Cross-net]: PKT AUROC=0.955 $\pm$ 0.040 AUPRC=0.999 $\pm$ 0.001 F1=0.338 $\pm$ 0.468 Rec=0.336 $\pm$ 0.469 FPR=0.089 $\pm$ 0.056 | NMAL F1=0.667 $\pm$ 0.000 AUROC=0.741 $\pm$ 0.180
- Torii        [Cross-net]: PKT AUROC=0.935 $\pm$ 0.070 AUPRC=0.207 $\pm$ 0.122 F1=0.231 $\pm$ 0.116 Rec=0.411 $\pm$ 0.063 FPR=0.010 $\pm$ 0.005 | NMAL F1=0.694 $\pm$ 0.153 AUROC=0.841 $\pm$ 0.180
- Benign       [Benign   ]: PKT AUROC=$-$ AUPRC=$-$ F1=$-$ Rec=$-$ FPR=0.082 $\pm$ 0.029 | NMAL F1=$-$ AUROC=$-$

### Paired with IoT-23 Benign Honeypots:
- HideAndSeek  [Unseen   ]: PKT AUROC=0.640 $\pm$ 0.065 AUPRC=0.630 $\pm$ 0.040 F1=0.491 $\pm$ 0.152 Rec=0.521 $\pm$ 0.331 FPR=0.456 $\pm$ 0.320
- Hakai        [Unseen   ]: PKT AUROC=0.899 $\pm$ 0.029 AUPRC=0.886 $\pm$ 0.035 F1=0.301 $\pm$ 0.413 Rec=0.336 $\pm$ 0.469 FPR=0.190 $\pm$ 0.213
- Muhstik      [Unseen   ]: PKT AUROC=0.750 $\pm$ 0.059 AUPRC=0.976 $\pm$ 0.007 F1=0.657 $\pm$ 0.231 Rec=0.553 $\pm$ 0.314 FPR=0.337 $\pm$ 0.178
- Kenjiro      [Unseen   ]: PKT AUROC=0.709 $\pm$ 0.020 AUPRC=0.973 $\pm$ 0.002 F1=0.725 $\pm$ 0.186 Rec=0.620 $\pm$ 0.270 FPR=0.382 $\pm$ 0.158
- Trojan       [Unseen   ]: PKT AUROC=0.975 $\pm$ 0.018 AUPRC=0.187 $\pm$ 0.244 F1=0.021 $\pm$ 0.016 Rec=0.444 $\pm$ 0.416 FPR=0.028 $\pm$ 0.007
- Mirai        [Cross-net]: PKT AUROC=0.534 $\pm$ 0.022 AUPRC=0.676 $\pm$ 0.012 F1=0.637 $\pm$ 0.121 Rec=0.635 $\pm$ 0.258 FPR=0.557 $\pm$ 0.271
- Gafgyt       [Cross-net]: PKT AUROC=0.944 $\pm$ 0.039 AUPRC=0.994 $\pm$ 0.004 F1=0.338 $\pm$ 0.467 Rec=0.336 $\pm$ 0.469 FPR=0.083 $\pm$ 0.032
- Torii        [Cross-net]: PKT AUROC=0.922 $\pm$ 0.063 AUPRC=0.061 $\pm$ 0.026 F1=0.084 $\pm$ 0.013 Rec=0.411 $\pm$ 0.063 FPR=0.023 $\pm$ 0.004
