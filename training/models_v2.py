"""
GPU-optimized Metasoma model.

Key changes from models.py:
  - Micro-batched forward pass: process K packets at once instead of one-by-one
  - Gossip applied as batched no_grad H-transforms between micro-batches
  - All tensors stay on GPU; no Python-level event loop
"""
import torch
import torch.nn as nn
from models import MemoryUpdater, MemoryMerger2, PACKET, GOSSIP


class TrainerV2(nn.Module):
    def __init__(self, Dfeat, Dmem, Ddev, Dpkt, cell_type=nn.GRUCell):
        super().__init__()
        self.Dfeat = Dfeat
        self.Dmem = Dmem
        self.updater = MemoryUpdater(Dfeat, Dmem, cell_type)
        self.merger = MemoryMerger2(Dmem, nn.GRUCell)
        self.dev_cls = nn.Linear(Dmem, Ddev)
        self.pkt_cls = nn.Linear(2 * Dmem + Dfeat, Dpkt)

    def _apply_gossip_batch(self, H, gossip_src_devs, gossip_dst_devs, gossip_ips):
        """Apply a batch of gossip events to H. Merger stays on the computation
        graph so it receives gradients from downstream packet predictions.

        Args:
            H: (Nprivs, max_id, Dmem)
            gossip_src_devs: (G,) source device indices
            gossip_dst_devs: (G,) destination device indices
            gossip_ips: (G, num_send) IP indices to sync
        """
        if len(gossip_src_devs) == 0:
            return H

        G, num_send = gossip_ips.shape
        # Flatten: (G * num_send,) pairs of (src_dev, ip) and (dst_dev, ip)
        src_devs_flat = gossip_src_devs.unsqueeze(1).expand_as(gossip_ips).reshape(-1)
        dst_devs_flat = gossip_dst_devs.unsqueeze(1).expand_as(gossip_ips).reshape(-1)
        ips_flat = gossip_ips.reshape(-1)

        Hsrc = H[src_devs_flat, ips_flat]  # (G*num_send, Dmem)
        Hdst = H[dst_devs_flat, ips_flat]  # (G*num_send, Dmem)

        # Merge: dst gets updated with src's knowledge (on graph so merger trains)
        Hdst_new = self.merger(Hsrc.detach(), Hdst)
        H = H.clone()  # avoid in-place on graph leaf
        H[dst_devs_flat, ips_flat] = Hdst_new

        return H

    def forward(self, H, packet_data, gossip_schedule, tbptt_interval=50):
        """
        Micro-batched forward pass.

        Args:
            H: (Nprivs, max_id, Dmem) memory tensor on device
            packet_data: dict with keys:
                'Isrc': (N,) source IP per packet
                'Idst': (N,) dest IP per packet
                'Xe': (N, Dfeat) features per packet
                'priv_mask_src': (N,) bool - is src a private device?
                'priv_mask_dst': (N,) bool - is dst a private device?
            gossip_schedule: list of (apply_at_idx, src_devs, dst_devs, ips) tuples
            tbptt_interval: detach H every N packets

        Returns:
            (pkt_outs, dev_outs) - classification logits
        """
        N = packet_data['Isrc'].shape[0]
        Isrc = packet_data['Isrc']
        Idst = packet_data['Idst']
        Xe = packet_data['Xe']
        priv_src = packet_data['priv_mask_src']
        priv_dst = packet_data['priv_mask_dst']
        device_ids_src = packet_data.get('device_ids_src')  # (N,) device index for src
        device_ids_dst = packet_data.get('device_ids_dst')  # (N,) device index for dst

        pkt_outs = []
        dev_outs = []

        # Sort gossip schedule by apply_at_idx for efficient lookup
        gossip_idx = 0

        for start in range(0, N, tbptt_interval):
            end = min(start + tbptt_interval, N)

            # Detach H at TBPTT boundary (before gossip so merger gets
            # gradients from packet predictions within this interval)
            if start > 0:
                H = H.detach()

            # Apply gossip events scheduled before this micro-batch
            while gossip_idx < len(gossip_schedule):
                apply_at, g_src, g_dst, g_ips = gossip_schedule[gossip_idx]
                if apply_at > start:
                    break
                H = self._apply_gossip_batch(H, g_src, g_dst, g_ips)
                gossip_idx += 1

            # Process packets in this micro-batch sequentially
            # (still sequential within micro-batch for correctness, but
            #  graph is bounded to tbptt_interval nodes)
            for i in range(start, end):
                src, dst = Isrc[i], Idst[i]
                xe = Xe[i:i+1]  # (1, Dfeat)

                # Determine which private devices observe this packet
                privs = []
                if priv_src[i]:
                    privs.append(src.item())
                if priv_dst[i]:
                    privs.append(dst.item())

                if len(privs) == 0:
                    continue

                privs_t = torch.tensor(privs, device=H.device)
                xe_rep = xe.expand(len(privs), -1)

                Hsrc_mem = H[privs_t, src]
                Hdst_mem = H[privs_t, dst]

                Hsrc_new, Hdst_new = self.updater(xe_rep, Hsrc_mem, Hdst_mem)

                pkt_out = self.pkt_cls(torch.cat((Hsrc_new, Hdst_new, xe_rep), dim=-1))
                pkt_outs.append(pkt_out)
                dev_outs.append(self.dev_cls(Hsrc_new))
                dev_outs.append(self.dev_cls(Hdst_new))

                H[privs_t, src] = Hsrc_new
                H[privs_t, dst] = Hdst_new

        # Apply remaining gossip
        while gossip_idx < len(gossip_schedule):
            _, g_src, g_dst, g_ips = gossip_schedule[gossip_idx]
            H = self._apply_gossip_batch(H, g_src, g_dst, g_ips)
            gossip_idx += 1

        if pkt_outs:
            pkt_outs = torch.cat(pkt_outs).squeeze()
            dev_outs = torch.cat(dev_outs).squeeze()
        else:
            pkt_outs = torch.empty(0, device=H.device)
            dev_outs = torch.empty(0, device=H.device)

        return pkt_outs, dev_outs
