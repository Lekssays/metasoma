"""
GPU-optimized data loading for Metasoma.

Key changes from data_loading.py:
  - Pre-packs packets as contiguous tensors (no Python list of tuples)
  - Pre-computes gossip schedule as batched index tensors
  - Caps gossip events per interval to prevent explosion
  - Returns GPU-transferrable dict instead of event list
"""
import random
import torch
import numpy as np


MAX_GOSSIP_PER_INTERVAL = 200  # max gossip events per TBPTT interval


def make_batch_v2(data, pos, avg_gossip_secs, num_send, batch_size, tbptt_interval=50):
    """Create a GPU-friendly batch from a window of packets.

    Returns:
        packet_data: dict of tensors describing all packets
        gossip_schedule: list of (apply_at_idx, src_devs, dst_devs, ips) for batched gossip
        labels: (Ye, Ymal, Yatk)
    """
    N = min(batch_size, data.t.shape[0] - pos)
    num_send = min(num_send, data.Nprivs)

    # Extract packet data as contiguous tensors
    Isrc = data.ids[pos:pos+N, 0].clone()
    Idst = data.ids[pos:pos+N, 1].clone()
    Xe = data.Xe[pos:pos+N].clone()

    priv_mask_src = (Isrc < data.Nprivs)
    priv_mask_dst = (Idst < data.Nprivs)

    # Labels
    Ye_list = []
    Ymal_list = []
    Yatk_list = []

    for i in range(N):
        src_priv = priv_mask_src[i].item()
        dst_priv = priv_mask_dst[i].item()
        n_privs = int(src_priv) + int(dst_priv)
        if n_privs == 0:
            continue
        for _ in range(n_privs):
            Ye_list.append(data.Ye[pos + i].item())
            Ymal_list.append(data.Ymal[2 * (pos + i)].item())
            Ymal_list.append(data.Ymal[2 * (pos + i) + 1].item())
            Yatk_list.append(data.Yatk[2 * (pos + i)].item())
            Yatk_list.append(data.Yatk[2 * (pos + i) + 1].item())

    Ye = torch.tensor(Ye_list, dtype=torch.float32)
    Ymal = torch.tensor(Ymal_list, dtype=torch.float32)
    Yatk = torch.tensor(Yatk_list, dtype=torch.float32)

    # Pre-compute gossip schedule
    gossip_schedule = _compute_gossip_schedule(
        data, pos, N, avg_gossip_secs, num_send, tbptt_interval)

    packet_data = {
        'Isrc': Isrc,
        'Idst': Idst,
        'Xe': Xe,
        'priv_mask_src': priv_mask_src,
        'priv_mask_dst': priv_mask_dst,
    }

    return packet_data, gossip_schedule, (Ye, Ymal, Yatk)


def _compute_gossip_schedule(data, pos, N, avg_gossip_secs, num_send, tbptt_interval):
    """Pre-compute gossip events grouped by TBPTT interval.

    Returns list of (apply_at_idx, src_devs_tensor, dst_devs_tensor, ips_tensor).
    """
    Nprivs = data.Nprivs
    if Nprivs < 2:
        return []

    schedule = []
    devs = list(range(Nprivs))

    # Initialize gossip timers per device
    tstart = data.t[pos].item()
    next_gossip = [tstart + random.uniform(0, avg_gossip_secs) for _ in range(Nprivs)]

    # Track seen peers (simplified)
    seen = [set([i]) for i in range(Nprivs)]

    # Process by TBPTT intervals
    for interval_start in range(0, N, tbptt_interval):
        interval_end = min(interval_start + tbptt_interval, N)
        t_end = data.t[pos + interval_end - 1].item()

        src_list = []
        dst_list = []
        ips_list = []

        # Update seen sets from packets in this interval
        for i in range(interval_start, interval_end):
            src_id = data.ids[pos + i, 0].item()
            dst_id = data.ids[pos + i, 1].item()
            if src_id < Nprivs:
                seen[src_id].add(dst_id)
            if dst_id < Nprivs:
                seen[dst_id].add(src_id)

        # Generate gossip events for devices whose timer fires in this interval
        for dev in range(Nprivs):
            count = 0
            while next_gossip[dev] < t_end and count < MAX_GOSSIP_PER_INTERVAL // Nprivs:
                # Pick a peer
                peers = [d for d in seen[dev] if d < Nprivs and d != dev]
                if not peers:
                    peers = [d for d in devs if d != dev]
                peer = random.choice(peers)

                # Pick IPs to send
                ips = random.sample(devs, min(num_send, len(devs)))

                src_list.append(dev)
                dst_list.append(peer)
                ips_list.append(ips)

                next_gossip[dev] += random.uniform(
                    avg_gossip_secs * 0.85, avg_gossip_secs * 1.15)
                count += 1

        if src_list:
            schedule.append((
                interval_start,
                torch.tensor(src_list, dtype=torch.long),
                torch.tensor(dst_list, dtype=torch.long),
                torch.tensor(ips_list, dtype=torch.long),
            ))

    return schedule


class DatasetV2(torch.utils.data.Dataset):
    """GPU-friendly dataset that returns pre-packed tensor dicts."""

    def __init__(self, data, windows, avg_gossip_secs, num_send, batch_size, tbptt_interval=50):
        super().__init__()
        self.data = data
        self.windows = windows
        self.avg_gossip_secs = avg_gossip_secs
        self.num_send = num_send
        self.batch_size = batch_size
        self.tbptt_interval = tbptt_interval

    def __len__(self):
        return len(self.windows)

    def __getitem__(self, idx):
        pos = self.windows[idx].item()
        return make_batch_v2(
            self.data, pos, self.avg_gossip_secs,
            self.num_send, self.batch_size, self.tbptt_interval)
