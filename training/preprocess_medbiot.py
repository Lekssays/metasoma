"""
Convert MedBIoT pcap files into the CSV format expected by data_preparation.py.

Output columns: ip_src, ip_dst, timestamp, length, protocol, traffic_type, port_src, port_dst

Usage:
    python training/preprocess_medbiot.py
"""
import csv
import os
import subprocess
import sys

PCAP_DIR = os.environ.get("MEDBIOT_PCAP_DIR", "data/raw_sources/medbiot")
OUTPUT_DIR = "data/raw/medbiot_csv"

# Each pcap maps to a botnet family and traffic type
# Naming convention: {family}_{leg|mal}_{variant}_{device}.pcap
#   leg = legitimate (benign), mal = malicious
#   For mal: CC = command-and-control, spread = spreading phase
FAMILIES = {
    'bashlite': {
        'mal': [
            'bashlite_mal_CC_fan.pcap', 'bashlite_mal_CC_light.pcap',
            'bashlite_mal_CC_lock.pcap', 'bashlite_mal_CC_switch.pcap',
            'bashlite_mal_spread_fan.pcap', 'bashlite_mal_spread_light.pcap',
            'bashlite_mal_spread_lock.pcap', 'bashlite_mal_spread_switch.pcap',
        ],
        'leg': [
            'bashlite_leg_fan.pcap', 'bashlite_leg_light.pcap',
            'bashlite_leg_lock.pcap', 'bashlite_leg_switch.pcap',
        ],
    },
    'mirai': {
        'mal': [
            'mirai_mal_CC_fan.pcap', 'mirai_mal_CC_light.pcap',
            'mirai_mal_CC_lock.pcap', 'mirai_mal_CC_switch.pcap',
            'mirai_mal_spread_fan.pcap', 'mirai_mal_spread_light.pcap',
            'mirai_mal_spread_lock.pcap', 'mirai_mal_spread_switch.pcap',
        ],
        'leg': [
            'mirai_leg_fan.pcap', 'mirai_leg_light.pcap',
            'mirai_leg_lock.pcap', 'mirai_leg_switch.pcap',
        ],
    },
    'torii': {
        'mal': [
            'torii_mal_fan.pcap', 'torii_mal_light.pcap',
            'torii_mal_lock.pcap', 'torii_mal_switch.pcap',
            'torii_mal_raspberry1.pcap', 'torii_mal_raspberry2.pcap',
        ],
        'leg': [
            'torii_leg_fan.pcap', 'torii_leg_light.pcap',
            'torii_leg_lock.pcap', 'torii_leg_switch.pcap',
            'torii_leg_raspberry1.pcap', 'torii_leg_raspberry2.pcap',
        ],
    },
}

MAX_PACKETS_PER_PCAP = 500_000


def extract_pcap(pcap_path, traffic_type, max_packets=MAX_PACKETS_PER_PCAP):
    """Extract packet rows from a pcap using tshark."""
    cmd = [
        'tshark', '-r', pcap_path,
        '-Y', 'ip.src and ip.dst',
        '-T', 'fields',
        '-e', 'ip.src',
        '-e', 'ip.dst',
        '-e', 'frame.time_epoch',
        '-e', 'frame.len',
        '-e', '_ws.col.Protocol',
        '-e', 'tcp.srcport',
        '-e', 'tcp.dstport',
        '-e', 'udp.srcport',
        '-e', 'udp.dstport',
        '-c', str(max_packets),
    ]

    result = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    rows = []
    for line in result.stdout.strip().split('\n'):
        if not line:
            continue
        fields = line.split('\t')
        if len(fields) < 5:
            continue

        ip_src, ip_dst, timestamp, length, protocol = fields[:5]

        # Skip rows with multiple IPs (tunneled packets)
        if ',' in ip_src or ',' in ip_dst:
            continue

        # Get ports (tcp or udp)
        tcp_sport = fields[5] if len(fields) > 5 else ''
        tcp_dport = fields[6] if len(fields) > 6 else ''
        udp_sport = fields[7] if len(fields) > 7 else ''
        udp_dport = fields[8] if len(fields) > 8 else ''

        port_src = tcp_sport or udp_sport or '0'
        port_dst = tcp_dport or udp_dport or '0'

        # Clean port values
        try:
            port_src = int(port_src.split(',')[0]) if port_src else 0
            port_dst = int(port_dst.split(',')[0]) if port_dst else 0
        except ValueError:
            port_src, port_dst = 0, 0

        rows.append([
            ip_src, ip_dst, timestamp, length,
            protocol.lower(), traffic_type,
            port_src, port_dst,
        ])

    return rows


def main():
    os.makedirs(OUTPUT_DIR, exist_ok=True)

    for family, pcaps in FAMILIES.items():
        print(f"\n=== {family.upper()} ===")

        all_rows = []
        for ttype, pcap_list in pcaps.items():
            traffic_type = 'mal' if ttype == 'mal' else 'ben'
            for pcap_name in pcap_list:
                pcap_path = os.path.join(PCAP_DIR, pcap_name)
                if not os.path.exists(pcap_path):
                    print(f"  SKIP (not found): {pcap_name}")
                    continue

                print(f"  Processing {pcap_name} ({traffic_type})...", end='', flush=True)
                rows = extract_pcap(pcap_path, traffic_type)
                print(f" {len(rows):,} packets")
                all_rows.extend(rows)

        # Sort by timestamp
        all_rows.sort(key=lambda r: float(r[2]))

        out_path = os.path.join(OUTPUT_DIR, f"{family}.csv")
        with open(out_path, 'w', newline='') as f:
            writer = csv.writer(f)
            writer.writerow(['ip_src', 'ip_dst', 'timestamp', 'length',
                             'protocol', 'traffic_type', 'port_src', 'port_dst'])
            writer.writerows(all_rows)

        n_mal = sum(1 for r in all_rows if r[5] == 'mal')
        n_ben = sum(1 for r in all_rows if r[5] == 'ben')
        print(f"  -> {out_path}: {len(all_rows):,} total ({n_mal:,} mal, {n_ben:,} ben)")

    # Also write a combined CSV
    print("\n=== COMBINED ===")
    all_families = []
    for family in FAMILIES:
        fpath = os.path.join(OUTPUT_DIR, f"{family}.csv")
        with open(fpath) as f:
            reader = csv.reader(f)
            header = next(reader)
            for row in reader:
                all_families.append(row)

    all_families.sort(key=lambda r: float(r[2]))
    combined_path = os.path.join(OUTPUT_DIR, "combined.csv")
    with open(combined_path, 'w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(header)
        writer.writerows(all_families)
    print(f"  -> {combined_path}: {len(all_families):,} total")


if __name__ == '__main__':
    main()
