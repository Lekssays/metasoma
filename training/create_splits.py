"""
Create a single deterministic 80/10/10 temporal split for ALL families.

Every family is split the same way: first 80% train, next 10% val, last 10% test.
Experiments then pick which families go where — but the split indices are shared.

Run once:  python training/create_splits.py
Output:    data/splits/splits.json
"""
import json
import os
import sys

import numpy as np
import pandas as pd

# ── Config ──────────────────────────────────────────────────────────────────

SEED = 42
MAX_PKTS = 500_000
CHUNK_SIZE = 5000
SPLITS_DIR = 'data/splits'

MEDBIOT_CSV_DIR = 'data/raw/medbiot_csv'
KITSUNE_CSV_DIR = 'data/raw/kitsune_csv'
IOT23_CSV_DIR = 'data/raw/iot23'

FAMILIES = {
    'kitsune_mirai':    [f'{KITSUNE_CSV_DIR}/mirai.csv'],
    'medbiot_bashlite': [f'{MEDBIOT_CSV_DIR}/bashlite.csv'],
    'medbiot_mirai':    [f'{MEDBIOT_CSV_DIR}/mirai.csv'],
    'medbiot_torii':    [f'{MEDBIOT_CSV_DIR}/torii.csv'],
    'iot23_Gagfyt':     [f'{IOT23_CSV_DIR}/CTU-IoT-Malware-Capture-60-1.csv'],
    'iot23_Mirai':      [f'{IOT23_CSV_DIR}/CTU-IoT-Malware-Capture-34-1.csv',
                         f'{IOT23_CSV_DIR}/CTU-IoT-Malware-Capture-44-1.csv'],
    'iot23_Torii':      [f'{IOT23_CSV_DIR}/CTU-IoT-Malware-Capture-20-1.csv',
                         f'{IOT23_CSV_DIR}/CTU-IoT-Malware-Capture-21-1.csv'],
    'iot23_Trojan':     [f'{IOT23_CSV_DIR}/CTU-IoT-Malware-Capture-42-1.csv'],
    'iot23_Hakai':      [f'{IOT23_CSV_DIR}/CTU-IoT-Malware-Capture-8-1.csv'],
    'iot23_Benign':     [f'{IOT23_CSV_DIR}/CTU-Honeypot-Capture-4-1.csv',
                         f'{IOT23_CSV_DIR}/CTU-Honeypot-Capture-5-1.csv'],
}


def load_and_subsample(paths, max_pkts=MAX_PKTS):
    dfs = []
    for p in paths:
        if not os.path.exists(p):
            print(f"  WARNING: {p} not found")
            continue
        dfs.append(pd.read_csv(p))
    if not dfs:
        return None
    data = pd.concat(dfs, ignore_index=True)
    data.sort_values('timestamp', inplace=True, ignore_index=True)
    if max_pkts > 0 and len(data) > max_pkts:
        n_chunks = max_pkts // CHUNK_SIZE
        stride = len(data) // n_chunks
        chunks = [data.iloc[i * stride : i * stride + CHUNK_SIZE] for i in range(n_chunks)]
        data = pd.concat(chunks, ignore_index=True)
    return data


def main():
    os.makedirs(SPLITS_DIR, exist_ok=True)

    splits = {
        'seed': SEED,
        'max_packets': MAX_PKTS,
        'chunk_size': CHUNK_SIZE,
        'train_ratio': 0.8,
        'val_ratio': 0.1,
        'test_ratio': 0.1,
        'families': {},
    }

    print("Loading and splitting all families (80/10/10 temporal)...\n")

    for key, paths in FAMILIES.items():
        df = load_and_subsample(paths)
        if df is None:
            continue

        n = len(df)
        train_end = int(n * 0.8)
        val_end = int(n * 0.9)

        mal = df['traffic_type'].eq('mal')
        mal_src = mal & (df['port_src'] > 10000)
        mal_dst = mal & (df['port_dst'] > 10000)
        atk_src = mal & (df['port_src'] < 10000)
        atk_dst = mal & (df['port_dst'] < 10000)

        info = {
            'paths': paths,
            'total_packets': n,
            'train_end': train_end,
            'val_end': val_end,
            'train_packets': train_end,
            'val_packets': val_end - train_end,
            'test_packets': n - val_end,
            # Overall mal rate
            'mal_rate': round(mal.mean(), 4),
            # Per-split mal rates
            'train_mal_rate': round(mal.iloc[:train_end].mean(), 4) if train_end > 0 else 0.0,
            'val_mal_rate': round(mal.iloc[train_end:val_end].mean(), 4) if val_end > train_end else 0.0,
            'test_mal_rate': round(mal.iloc[val_end:].mean(), 4) if n > val_end else 0.0,
            # Per-split NMAL/NATK rates (for reference)
            'train_nmal_rate': round((mal_src.iloc[:train_end].sum() + mal_dst.iloc[:train_end].sum()) / max(2 * train_end, 1), 4),
            'train_natk_rate': round((atk_src.iloc[:train_end].sum() + atk_dst.iloc[:train_end].sum()) / max(2 * train_end, 1), 4),
        }

        dataset = key.split('_')[0]
        info['dataset'] = dataset

        splits['families'][key] = info

        print(f"  {key:25s}  total={n:>8,}  train={train_end:>8,}  val={val_end - train_end:>6,}  test={n - val_end:>6,}  "
              f"mal: {info['train_mal_rate']:.3f}/{info['val_mal_rate']:.3f}/{info['test_mal_rate']:.3f}")

    # Save
    out_path = os.path.join(SPLITS_DIR, 'splits.json')
    with open(out_path, 'w') as f:
        json.dump(splits, f, indent=2)
    print(f"\nSaved: {out_path}")
    print(f"Families: {len(splits['families'])}")


if __name__ == '__main__':
    main()
