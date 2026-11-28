"""
Preprocess IoT-23 Zeek conn.log.labeled files into the CSV format
expected by data_preparation.py.

Expected output columns: ip_src, ip_dst, timestamp, length, protocol, traffic_type, port_src, port_dst
"""
import csv
import glob
import ipaddress
import os
import sys
from pathlib import Path

RAW_INPUT_DIR = os.environ.get("IOT23_RAW_DIR", "data/raw_sources/iot23")
RAW_OUTPUT_DIR = "data/raw/iot23"

# Cap per-capture to avoid memory issues on huge captures (50M+ lines)
MAX_ROWS_PER_CAPTURE = 2_000_000


def is_ipv4(addr):
    try:
        ipaddress.IPv4Address(addr)
        return True
    except (ipaddress.AddressValueError, ValueError):
        return False


def parse_conn_log(filepath, max_rows=MAX_ROWS_PER_CAPTURE):
    rows = []
    count = 0
    with open(filepath, "r") as f:
        for line in f:
            if line.startswith("#"):
                continue

            parts = line.rstrip("\n").split("\t")
            if len(parts) < 21:
                continue

            ts = parts[0]
            ip_src = parts[2]
            port_src = parts[3]
            ip_dst = parts[4]
            port_dst = parts[5]
            proto = parts[6]
            orig_ip_bytes = parts[17]
            resp_ip_bytes = parts[19]

            # label is space-appended to the last tab-field
            last_field = parts[20]
            label_parts = last_field.split()
            # label_parts: [tunnel_parents, label, detailed-label]
            if len(label_parts) >= 2:
                label = label_parts[-2]
            else:
                continue

            # Skip non-IPv4
            if not is_ipv4(ip_src) or not is_ipv4(ip_dst):
                continue

            # Skip unset timestamps
            if ts == "-":
                continue

            # Compute length from IP bytes, default to 0 if unset
            try:
                length = int(orig_ip_bytes) if orig_ip_bytes != "-" else 0
                length += int(resp_ip_bytes) if resp_ip_bytes != "-" else 0
            except ValueError:
                length = 0

            # Map ports, default to 0 if unset
            try:
                port_src_int = int(port_src) if port_src != "-" else 0
            except ValueError:
                port_src_int = 0
            try:
                port_dst_int = int(port_dst) if port_dst != "-" else 0
            except ValueError:
                port_dst_int = 0

            traffic_type = "mal" if label == "Malicious" else "ben"

            rows.append([
                ip_src, ip_dst, ts, length, proto, traffic_type,
                port_src_int, port_dst_int
            ])

            count += 1
            if count >= max_rows:
                break

    return rows


def main():
    captures = sorted(glob.glob(os.path.join(RAW_INPUT_DIR, "*/bro/conn.log.labeled")))
    print(f"Found {len(captures)} captures")

    os.makedirs(RAW_OUTPUT_DIR, exist_ok=True)

    total = 0
    for cap_path in captures:
        cap_name = Path(cap_path).parts[-3]
        print(f"Processing {cap_name}...")

        rows = parse_conn_log(cap_path)
        print(f"  -> {len(rows)} rows")

        if len(rows) == 0:
            continue

        out_path = os.path.join(RAW_OUTPUT_DIR, f"{cap_name}.csv")
        with open(out_path, "w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["ip_src", "ip_dst", "timestamp", "length", "protocol",
                             "traffic_type", "port_src", "port_dst"])
            writer.writerows(rows)

        total += len(rows)
        print(f"  -> Wrote {out_path}")

    print(f"\nTotal rows: {total}")


if __name__ == "__main__":
    main()
