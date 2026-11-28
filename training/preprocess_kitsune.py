"""
Convert Kitsune Mirai pcap into the CSV format expected by train_v2.py.

Output columns: ip_src, ip_dst, timestamp, length, protocol, traffic_type, port_src, port_dst

Labels: The first 121,621 packets are benign, the rest (642,516) are malicious.
The label file (mirai_labels.csv) has one 0/1 per line matching packet order.

Usage:
    python training/preprocess_kitsune.py
"""
import csv
import os
import subprocess
import sys

PCAP_PATH = os.environ.get("KITSUNE_PCAP_PATH", "data/raw_sources/kitsune/Mirai_pcap.pcap")
LABELS_PATH = os.environ.get("KITSUNE_LABELS_PATH", "data/raw_sources/kitsune/mirai_labels.csv")
OUTPUT_DIR = "data/raw/kitsune_csv"
OUTPUT_FILE = os.path.join(OUTPUT_DIR, "mirai.csv")


def main():
    os.makedirs(OUTPUT_DIR, exist_ok=True)

    # Load labels
    print("Loading labels...")
    with open(LABELS_PATH) as f:
        labels = [int(line.strip()) for line in f]
    print(f"  {len(labels):,} labels (ben={labels.count(0):,}, mal={labels.count(1):,})")

    # Extract packets with tshark - include frame.number for label alignment
    print(f"Extracting packets from {PCAP_PATH}...")
    cmd = [
        'tshark', '-r', PCAP_PATH,
        '-Y', 'ip.src and ip.dst',
        '-T', 'fields',
        '-e', 'frame.number',
        '-e', 'ip.src',
        '-e', 'ip.dst',
        '-e', 'frame.time_epoch',
        '-e', 'frame.len',
        '-e', '_ws.col.Protocol',
        '-e', 'tcp.srcport',
        '-e', 'tcp.dstport',
        '-e', 'udp.srcport',
        '-e', 'udp.dstport',
    ]

    result = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
    if result.returncode != 0:
        print(f"tshark error: {result.stderr[:500]}")
        sys.exit(1)

    lines = result.stdout.strip().split('\n')
    print(f"  tshark extracted {len(lines):,} lines")

    # Match packets to labels
    # tshark with -Y filter may skip non-IP packets, so we track packet index
    # The labels correspond to ALL packets (including non-IP), but the Kitsune
    # dataset was built from the same filter, so indices should align.
    rows = []
    skipped = 0
    for line in lines:
        if not line:
            continue
        fields = line.split('\t')
        if len(fields) < 6:
            skipped += 1
            continue

        frame_num = fields[0]
        ip_src, ip_dst, timestamp, length, protocol = fields[1:6]

        if ',' in ip_src or ',' in ip_dst:
            skipped += 1
            continue

        # Get ports
        tcp_sport = fields[6] if len(fields) > 6 else ''
        tcp_dport = fields[7] if len(fields) > 7 else ''
        udp_sport = fields[8] if len(fields) > 8 else ''
        udp_dport = fields[9] if len(fields) > 9 else ''

        port_src = tcp_sport or udp_sport or '0'
        port_dst = tcp_dport or udp_dport or '0'

        try:
            port_src = int(port_src.split(',')[0]) if port_src else 0
            port_dst = int(port_dst.split(',')[0]) if port_dst else 0
        except ValueError:
            port_src, port_dst = 0, 0

        # Label: use frame.number (1-indexed) to look up from labels array
        pkt_idx = int(frame_num) - 1  # frame numbers are 1-based
        if pkt_idx < len(labels):
            traffic_type = 'mal' if labels[pkt_idx] == 1 else 'ben'
        else:
            traffic_type = 'mal'

        rows.append([
            ip_src, ip_dst, timestamp, length,
            protocol.lower(), traffic_type,
            port_src, port_dst,
        ])

    print(f"  Parsed {len(rows):,} valid packets, skipped {skipped:,}")

    # Sort by timestamp
    rows.sort(key=lambda r: float(r[2]))

    with open(OUTPUT_FILE, 'w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['ip_src', 'ip_dst', 'timestamp', 'length',
                         'protocol', 'traffic_type', 'port_src', 'port_dst'])
        writer.writerows(rows)

    n_mal = sum(1 for r in rows if r[5] == 'mal')
    n_ben = sum(1 for r in rows if r[5] == 'ben')
    print(f"\n  -> {OUTPUT_FILE}: {len(rows):,} total ({n_mal:,} mal, {n_ben:,} ben)")


if __name__ == '__main__':
    main()
