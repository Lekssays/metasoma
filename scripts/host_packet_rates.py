"""Per-host packet rate in raw captures (Section 5.8).

Counts, for each private IP address, the packets it sends or receives in each
1 s window, and compares them with the Raspberry Pi 3B single-core ceiling.

Usage: python scripts/host_packet_rates.py data/raw/kitsune_csv/mirai.csv \
           data/raw/medbiot_csv/torii.csv
"""
import sys
import numpy as np
import pandas as pd

CAP = 179.6  # Pi 3B single-core ceiling, pkt/s (system_benchmark_rpi3b)

for path in sys.argv[1:]:
    counts = []
    for ch in pd.read_csv(path, usecols=["ip_src", "ip_dst", "timestamp"], chunksize=2_000_000):
        sec = ch["timestamp"].astype(float).astype(np.int64)
        both = pd.concat([pd.DataFrame({"ip": ch["ip_src"], "s": sec}),
                          pd.DataFrame({"ip": ch["ip_dst"], "s": sec})])
        both = both[both["ip"].astype(str).str.match(r"^(192\.168|10\.|172\.(1[6-9]|2\d|3[01]))\.")]
        counts.append(both.groupby(["ip", "s"]).size())
    c = pd.concat(counts).groupby(level=[0, 1]).sum()
    per_dev = c.groupby(level=0)
    span = per_dev.apply(lambda x: x.index.get_level_values(1).max() - x.index.get_level_values(1).min() + 1)
    avg = per_dev.sum() / span
    v = c.values
    print(f"{path.split('/')[-1]}: hosts={per_dev.ngroups} active host-seconds={len(v)} "
          f"span={span.max()} s")
    print(f"  per-host average rate: median {avg.median():.2f}, max {avg.max():.2f} pkt/s")
    print(f"  active 1 s windows: median {np.median(v):.0f}, p99 {np.percentile(v, 99):.0f}, max {v.max()} pkt/s; "
          f"share <= {CAP}: {100 * (v <= CAP).mean():.2f}%")
    top = c.groupby(level=0).max().sort_values(ascending=False).head(3)
    print("  busiest hosts (peak 1 s):", {k: int(x) for k, x in top.items()})
    over = c[c > CAP]
    print(f"  windows above {CAP}: {over.index.get_level_values(1).nunique()} distinct seconds, "
          f"{len(over)} host-seconds")
    for ip, g in over.groupby(level=0):
        print(f"    {ip}: {len(g)} s above, peak {int(g.max())} pkt/s")
