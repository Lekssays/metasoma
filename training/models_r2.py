"""
Core neural architectures, baselines, and Masked Autoregressive Flow (MAF)
for Metasoma R2 (ACM TOPS).

Models implemented under identical feature & split conditions (R2 #7 & #8b):
  1. MetasomaModel:
     - centralized=True  -> Centralized LiMNet (single global memory table)
     - merger_type='gru' -> Metasoma (trainable GRU memory merger)
     - merger_type='mean'-> Simple EMA/mean embedding aggregation (0.5*h_dst + 0.5*h_src)
     - merger_type='max' -> Element-wise max embedding aggregation
     - merger_type='none'-> Local-Only inference (no gossiping)
  2. PacketOnlyMLP:
     - Classifies packets & instantaneous endpoints solely from packet header Xe
       (no recurrent device memory, no gossip).
  3. DecentralizedVotingModel:
     - Local GRU updater + local classifiers per device; gossips scalar probability
       predictions (p_mal, p_atk) instead of D-dim embeddings and fuses via
       confidence-weighted averaging.
  4. MaskedAutoregressiveFlow (pure PyTorch MADE MAF):
     - Exact Papamakarios et al. (2017) 4-layer affine autoregressive flow with
       exact analytical log_prob(x) supporting full autograd gradients for
       white-box adaptive forgery attacks (R2 #8b).
"""
from typing import Dict, List, Optional, Tuple

import math
import torch
import torch.nn as nn
import torch.nn.functional as F


class MemoryUpdater(nn.Module):
    def __init__(self, d_feat: int, d_mem: int):
        super().__init__()
        self.incoming = nn.GRUCell(d_feat + d_mem, d_mem)
        self.outgoing = nn.GRUCell(d_feat + d_mem, d_mem)

    def forward(self, xe: torch.Tensor, h_src: torch.Tensor, h_dst: torch.Tensor):
        src_in = torch.cat((h_dst, xe), dim=-1)
        dst_in = torch.cat((h_src, xe), dim=-1)
        return self.outgoing(src_in, h_src), self.incoming(dst_in, h_dst)


class GRUMerger(nn.Module):
    def __init__(self, d_mem: int):
        super().__init__()
        self.cell = nn.GRUCell(d_mem, d_mem)

    def forward(self, h_src: torch.Tensor, h_dst: torch.Tensor) -> torch.Tensor:
        return self.cell(h_src, h_dst)


class MetasomaModel(nn.Module):
    """Unified GRL memory network supporting LiMNet, Metasoma-GRU, Mean, Max, Local-Only."""

    def __init__(
        self,
        d_feat: int,
        d_mem: int = 32,
        d_dev: int = 2,
        d_pkt: int = 1,
        merger_type: str = "gru",
    ):
        super().__init__()
        assert merger_type in ("gru", "mean", "max", "none"), f"Invalid merger_type: {merger_type}"
        self.d_feat = d_feat
        self.d_mem = d_mem
        self.merger_type = merger_type
        self.updater = MemoryUpdater(d_feat, d_mem)
        self.merger = GRUMerger(d_mem) if merger_type == "gru" else None
        self.dev_cls = nn.Linear(d_mem, d_dev)
        self.pkt_cls = nn.Linear(2 * d_mem + d_feat, d_pkt)

    def merge_vectors(self, h_src: torch.Tensor, h_dst: torch.Tensor) -> torch.Tensor:
        if self.merger_type == "gru":
            return self.merger(h_src, h_dst)
        elif self.merger_type == "mean":
            # Only average if destination already holds a non-zero memory; else copy
            dst_nonzero = (h_dst.abs().sum(dim=-1, keepdim=True) > 1e-8).float()
            return dst_nonzero * (0.5 * h_dst + 0.5 * h_src) + (1.0 - dst_nonzero) * h_src
        elif self.merger_type == "max":
            dst_nonzero = (h_dst.abs().sum(dim=-1, keepdim=True) > 1e-8).float()
            return dst_nonzero * torch.maximum(h_dst, h_src) + (1.0 - dst_nonzero) * h_src
        return h_dst

    def _apply_gossip_batch(
        self,
        H: torch.Tensor,
        g_src: torch.Tensor,
        g_dst: torch.Tensor,
        g_ips: torch.Tensor,
        collect_buf: Optional[List[torch.Tensor]] = None,
    ) -> torch.Tensor:
        if self.merger_type == "none" or g_src.numel() == 0:
            return H
        src_flat = g_src.unsqueeze(1).expand_as(g_ips).reshape(-1)
        dst_flat = g_dst.unsqueeze(1).expand_as(g_ips).reshape(-1)
        ips_flat = g_ips.reshape(-1)

        Hsrc = H[src_flat, ips_flat]
        Hdst = H[dst_flat, ips_flat]

        if collect_buf is not None:
            # Collect non-zero gossiped memories for MAF forgery detector training
            nz = Hsrc.abs().sum(dim=-1) > 1e-6
            if nz.any():
                collect_buf.append(Hsrc[nz].detach().cpu())

        Hdst_new = self.merge_vectors(Hsrc.detach(), Hdst)
        H = H.clone()
        H[dst_flat, ips_flat] = Hdst_new
        return H

    def forward(
        self,
        packet_data: Dict,
        gossip_schedule: List,
        device: torch.device,
        collect_gossip_buf: Optional[List[torch.Tensor]] = None,
    ) -> Tuple[torch.Tensor, torch.Tensor]:
        Nprivs = packet_data["Nprivs"]
        max_id = packet_data["max_id"]
        Xe = packet_data["Xe"].to(device)
        intervals = packet_data["intervals"]

        H = torch.zeros(Nprivs, max_id, self.d_mem, device=device)

        pkt_outs: List[torch.Tensor] = []
        dev_outs: List[torch.Tensor] = []
        g_idx = 0

        for interval_i, (start, chunk) in enumerate(intervals):
            if interval_i > 0:
                H = H.detach()

            # Apply scheduled gossip events before this TBPTT interval
            while g_idx < len(gossip_schedule):
                apply_at, gs, gd, gips = gossip_schedule[g_idx]
                if apply_at > start:
                    break
                H = self._apply_gossip_batch(
                    H, gs.to(device), gd.to(device), gips.to(device), collect_gossip_buf
                )
                g_idx += 1

            if not chunk:
                continue

            # Sequential packet updates within the TBPTT micro-batch
            # Pure GPU tensor views + clone() avoids all CPU-GPU sync overhead
            for pkt_i, src, dst, obs in chunk:
                xe = Xe[pkt_i : pkt_i + 1]  # (1, Dfeat)
                if len(obs) == 1:
                    o0 = obs[0]
                    h_s = H[o0, src].clone().unsqueeze(0)
                    h_d = H[o0, dst].clone().unsqueeze(0)
                    h_s_new, h_d_new = self.updater(xe, h_s, h_d)
                    pkt_outs.append(self.pkt_cls(torch.cat((h_s_new, h_d_new, xe), dim=-1)))
                    dev_outs.append(self.dev_cls(h_s_new))
                    dev_outs.append(self.dev_cls(h_d_new))
                    H[o0, src] = h_s_new.squeeze(0)
                    H[o0, dst] = h_d_new.squeeze(0)
                else:
                    o0, o1 = obs[0], obs[1]
                    h_s = torch.stack((H[o0, src], H[o1, src]), dim=0).clone()
                    h_d = torch.stack((H[o0, dst], H[o1, dst]), dim=0).clone()
                    xe_2 = xe.expand(2, -1)
                    h_s_new, h_d_new = self.updater(xe_2, h_s, h_d)
                    pkt_outs.append(self.pkt_cls(torch.cat((h_s_new, h_d_new, xe_2), dim=-1)))
                    # Preserve exact interleaved order: for each obs: (src, dst)
                    d_s = self.dev_cls(h_s_new)  # (2, 2)
                    d_d = self.dev_cls(h_d_new)  # (2, 2)
                    dev_outs.append(torch.stack((d_s[0], d_d[0], d_s[1], d_d[1]), dim=0))
                    H[o0, src] = h_s_new[0]
                    H[o1, src] = h_s_new[1]
                    H[o0, dst] = h_d_new[0]
                    H[o1, dst] = h_d_new[1]

        # Apply any trailing gossip events (also populates collect_gossip_buf)
        while g_idx < len(gossip_schedule):
            _, gs, gd, gips = gossip_schedule[g_idx]
            H = self._apply_gossip_batch(
                H, gs.to(device), gd.to(device), gips.to(device), collect_gossip_buf
            )
            g_idx += 1

        if pkt_outs:
            p_out = torch.cat(pkt_outs, dim=0).reshape(-1)
            d_out = torch.cat(dev_outs, dim=0).reshape(-1, 2)
        else:
            p_out = torch.empty(0, device=device)
            d_out = torch.empty(0, 2, device=device)
        return p_out, d_out

    def forward_batched(
        self,
        packed: Dict,
        device: torch.device,
        collect_gossip_buf: Optional[List[torch.Tensor]] = None,
        train_loss_args: Optional[Tuple] = None,
    ) -> Tuple[torch.Tensor, torch.Tensor]:
        """Ultra-fast L1-cache-resident H_sub vectorized TBPTT forward (and optional per-chunk backward).

        Extracts only active (b, observer, ip) slots per 50-step TBPTT interval into a
        compact H_sub tensor (~64 KB vs 111 MB), keeping autograd strictly local to
        active entries (~10x faster, ~20x lower VRAM, 100% mathematically identical).

        If train_loss_args=(ye_gpu, ymal_gpu, yatk_gpu, pw_tensors) is provided,
        accumulates exact gradients via per-interval TBPTT backward() and returns
        (total_loss_scalar_tensor, empty_tensor).
        """
        B = packed["B"]
        N = packed["N"]
        Nprivs = packed["Nprivs"]
        max_id = packed["max_id"]
        tbptt = packed["tbptt_interval"]
        stride_b = (Nprivs + 1) * max_id
        stride_o = max_id

        H = torch.zeros(B * stride_b, self.d_mem, device=device)

        b_all = packed["b_idx"].to(device, non_blocking=True)
        o_all = packed["o_idx"].to(device, non_blocking=True)
        s_all = packed["s_idx"].to(device, non_blocking=True)
        d_all = packed["d_idx"].to(device, non_blocking=True)
        v_all = packed["valid"].to(device, non_blocking=True)
        xe_all = packed["Xe"].to(device, non_blocking=True)
        goss_map = packed["gossip_by_interval"]

        flat_s_all = (b_all * stride_b + o_all * stride_o + s_all).contiguous()
        flat_d_all = (b_all * stride_b + o_all * stride_o + d_all).contiguous()

        pkt_outs: List[torch.Tensor] = []
        dev_outs: List[torch.Tensor] = []

        do_chunk_bwd = train_loss_args is not None
        if do_chunk_bwd:
            ye_all_t, ymal_all_t, yatk_all_t, pw_tensors = train_loss_args
            total_valid = max(int(ye_all_t.numel()), 1)
            lbl_ptr = 0
            total_loss_val = 0.0

        for start in range(0, N, tbptt):
            end = min(start + tbptt, N)
            L = end - start
            fs_c = flat_s_all[start:end]  # (L, K)
            fd_c = flat_d_all[start:end]  # (L, K)

            g_entry = goss_map.get(start)
            has_goss = (g_entry is not None) and (self.merger_type != "none")
            if has_goss:
                gb, gs, gd, gip = (t.to(device, non_blocking=True) for t in g_entry)
                g_src_flat = gb * stride_b + gs * stride_o + gip
                g_dst_flat = gb * stride_b + gd * stride_o + gip
                both = torch.cat((fs_c.reshape(-1), fd_c.reshape(-1), g_dst_flat))
            else:
                both = torch.cat((fs_c.reshape(-1), fd_c.reshape(-1)))

            uniq, inv = torch.unique(both, return_inverse=True)
            n_pkt_idx = fs_c.numel()
            ls = inv[:n_pkt_idx].view(L, -1)
            ld = inv[n_pkt_idx : 2 * n_pkt_idx].view(L, -1)

            H_sub = H.index_select(0, uniq).detach()

            if has_goss:
                lg_dst = inv[2 * n_pkt_idx :]
                Hsrc = H.index_select(0, g_src_flat).detach()
                Hdst = H_sub.index_select(0, lg_dst)
                if collect_gossip_buf is not None:
                    nz = Hsrc.abs().sum(dim=-1) > 1e-6
                    if nz.any():
                        collect_gossip_buf.append(Hsrc[nz].detach().cpu())
                Hdst_new = self.merge_vectors(Hsrc, Hdst)
                H_sub = H_sub.clone()
                H_sub[lg_dst] = Hdst_new

            hs_buf: List[torch.Tensor] = []
            hd_buf: List[torch.Tensor] = []
            for i in range(L):
                fi_s = ls[i]
                fi_d = ld[i]
                xei = xe_all[start + i]
                h_s = H_sub.index_select(0, fi_s)
                h_d = H_sub.index_select(0, fi_d)
                h_s_new, h_d_new = self.updater(xei, h_s, h_d)
                H_sub[fi_s] = h_s_new
                H_sub[fi_d] = h_d_new
                hs_buf.append(h_s_new)
                hd_buf.append(h_d_new)

            vm = v_all[start:end]
            HS = torch.stack(hs_buf, dim=0)[vm]
            HD = torch.stack(hd_buf, dim=0)[vm]
            XE = xe_all[start:end][vm]
            m_cnt = HS.shape[0]
            if m_cnt > 0:
                p_c = self.pkt_cls(torch.cat((HS, HD, XE), dim=-1)).reshape(-1)
                ds = self.dev_cls(HS)
                dd = self.dev_cls(HD)
                d_c = torch.stack((ds, dd), dim=1).reshape(-1, 2)
                if do_chunk_bwd:
                    pw_pkt, pw_mal, pw_atk = pw_tensors
                    ye_c = ye_all_t[lbl_ptr : lbl_ptr + m_cnt]
                    ymal_c = ymal_all_t[2 * lbl_ptr : 2 * (lbl_ptr + m_cnt)]
                    yatk_c = yatk_all_t[2 * lbl_ptr : 2 * (lbl_ptr + m_cnt)]
                    lbl_ptr += m_cnt
                    weight = m_cnt / total_valid
                    chunk_loss = weight * (
                        F.binary_cross_entropy_with_logits(p_c, ye_c, pos_weight=pw_pkt)
                        + F.binary_cross_entropy_with_logits(d_c[:, 0], ymal_c, pos_weight=pw_mal)
                        + F.binary_cross_entropy_with_logits(d_c[:, 1], yatk_c, pos_weight=pw_atk)
                    )
                    chunk_loss.backward()
                    total_loss_val += float(chunk_loss.item())
                else:
                    pkt_outs.append(p_c)
                    dev_outs.append(d_c)

            with torch.no_grad():
                H.index_copy_(0, uniq, H_sub.detach())

        if do_chunk_bwd:
            return torch.tensor(total_loss_val, device=device), torch.empty(0, 2, device=device)
        if pkt_outs:
            return torch.cat(pkt_outs, dim=0), torch.cat(dev_outs, dim=0)
        return torch.empty(0, device=device), torch.empty(0, 2, device=device)


class PacketOnlyMLP(nn.Module):
    """Packet-only baseline: predicts pkt, src(mal,atk), dst(mal,atk) from Xe alone."""

    def __init__(self, d_feat: int, hidden: int = 64):
        super().__init__()
        self.net = nn.Sequential(
            nn.Linear(d_feat, hidden),
            nn.ReLU(),
            nn.Linear(hidden, hidden),
            nn.ReLU(),
        )
        self.pkt_head = nn.Linear(hidden, 1)
        self.src_head = nn.Linear(hidden, 2)
        self.dst_head = nn.Linear(hidden, 2)

    def forward(self, packet_data: Dict, gossip_schedule: List, device: torch.device, **kwargs):
        Xe = packet_data["Xe"].to(device)
        intervals = packet_data["intervals"]
        idxs = []
        for _, chunk in intervals:
            for pkt_i, _, _, obs in chunk:
                for _ in obs:
                    idxs.append(pkt_i)
        if not idxs:
            return torch.empty(0, device=device), torch.empty(0, 2, device=device)
        idx_t = torch.tensor(idxs, dtype=torch.long, device=device)
        h = self.net(Xe[idx_t])
        p_out = self.pkt_head(h).reshape(-1)
        d_src = self.src_head(h)  # (M, 2)
        d_dst = self.dst_head(h)  # (M, 2)
        # Interleave src, dst to match [src0, dst0, src1, dst1, ...]
        d_out = torch.stack((d_src, d_dst), dim=1).reshape(-1, 2)
        return p_out, d_out

    def forward_batched(self, packed: Dict, device: torch.device, **kwargs):
        vm = packed["valid"].to(device, non_blocking=True)
        XE = packed["Xe"].to(device, non_blocking=True)[vm]
        if XE.numel() == 0:
            return torch.empty(0, device=device), torch.empty(0, 2, device=device)
        h = self.net(XE)
        p_out = self.pkt_head(h).reshape(-1)
        d_src = self.src_head(h)
        d_dst = self.dst_head(h)
        d_out = torch.stack((d_src, d_dst), dim=1).reshape(-1, 2)
        return p_out, d_out


class DecentralizedVotingModel(nn.Module):
    """Decentralized prediction/confidence-voting baseline (gossips scalar logits, not embeddings).

    Each device runs a local MemoryUpdater + classifiers (identical to Local-Only),
    and during gossip exchanges its 2-D scalar device scores (mal, atk) rather than
    D-dimensional embeddings. Receivers aggregate incoming scalar scores with their
    local confidence via max-risk / confidence-weighted fusion.
    """

    def __init__(self, d_feat: int, d_mem: int = 32):
        super().__init__()
        self.d_feat = d_feat
        self.d_mem = d_mem
        self.updater = MemoryUpdater(d_feat, d_mem)
        self.dev_cls = nn.Linear(d_mem, 2)
        self.pkt_cls = nn.Linear(2 * d_mem + d_feat, 1)

    def forward(self, packet_data: Dict, gossip_schedule: List, device: torch.device, **kwargs):
        Nprivs = packet_data["Nprivs"]
        max_id = packet_data["max_id"]
        Xe = packet_data["Xe"].to(device)
        intervals = packet_data["intervals"]

        H = torch.zeros(Nprivs, max_id, self.d_mem, device=device)
        # Per-device scalar alert table S: (Nprivs, max_id, 2) storing max/fused gossiped logits
        S = torch.full((Nprivs, max_id, 2), -1e4, device=device)
        S_valid = torch.zeros((Nprivs, max_id, 1), dtype=torch.bool, device=device)

        pkt_outs: List[torch.Tensor] = []
        dev_outs: List[torch.Tensor] = []
        g_idx = 0

        for interval_i, (start, chunk) in enumerate(intervals):
            if interval_i > 0:
                H = H.detach()
                S = S.detach()

            while g_idx < len(gossip_schedule):
                apply_at, gs, gd, gips = gossip_schedule[g_idx]
                if apply_at > start:
                    break
                gs, gd, gips = gs.to(device), gd.to(device), gips.to(device)
                src_flat = gs.unsqueeze(1).expand_as(gips).reshape(-1)
                dst_flat = gd.unsqueeze(1).expand_as(gips).reshape(-1)
                ips_flat = gips.reshape(-1)

                # Sender computes scalar prediction from its local embedding/score
                with torch.no_grad():
                    s_mem = H[src_flat, ips_flat]
                    has_mem = s_mem.abs().sum(dim=-1, keepdim=True) > 1e-6
                    local_score = self.dev_cls(s_mem)
                    prev_s = S[src_flat, ips_flat]
                    prev_v = S_valid[src_flat, ips_flat]
                    src_score = torch.where(prev_v, torch.maximum(local_score, prev_s), local_score)
                    src_has = has_mem | prev_v

                    dst_s = S[dst_flat, ips_flat]
                    dst_v = S_valid[dst_flat, ips_flat]
                    fused = torch.where(
                        src_has,
                        torch.where(dst_v, 0.5 * dst_s + 0.5 * src_score, src_score),
                        dst_s,
                    )
                    S[dst_flat, ips_flat] = fused
                    S_valid[dst_flat, ips_flat] = dst_v | src_has
                g_idx += 1

            for pkt_i, src, dst, obs in chunk:
                xe = Xe[pkt_i : pkt_i + 1]
                for o in obs:
                    h_s = H[o, src].clone().unsqueeze(0)
                    h_d = H[o, dst].clone().unsqueeze(0)
                    h_s_new, h_d_new = self.updater(xe, h_s, h_d)
                    pkt_outs.append(self.pkt_cls(torch.cat((h_s_new, h_d_new, xe), dim=-1)))

                    ds = self.dev_cls(h_s_new)
                    dd = self.dev_cls(h_d_new)
                    if S_valid[o, src, 0]:
                        ds = 0.5 * ds + 0.5 * S[o, src].unsqueeze(0)
                    if S_valid[o, dst, 0]:
                        dd = 0.5 * dd + 0.5 * S[o, dst].unsqueeze(0)
                    dev_outs.append(ds)
                    dev_outs.append(dd)

                    H[o, src] = h_s_new.squeeze(0)
                    H[o, dst] = h_d_new.squeeze(0)
                    S[o, src] = ds.detach().squeeze(0)
                    S[o, dst] = dd.detach().squeeze(0)
                    S_valid[o, src, 0] = True
                    S_valid[o, dst, 0] = True

        if pkt_outs:
            return torch.cat(pkt_outs, dim=0).reshape(-1), torch.cat(dev_outs, dim=0).reshape(-1, 2)
        return torch.empty(0, device=device), torch.empty(0, 2, device=device)

    def forward_batched(self, packed: Dict, device: torch.device, train_loss_args: Optional[Tuple] = None, **kwargs):
        B = packed["B"]
        N = packed["N"]
        Nprivs = packed["Nprivs"]
        max_id = packed["max_id"]
        tbptt = packed["tbptt_interval"]
        stride_b = (Nprivs + 1) * max_id
        stride_o = max_id

        H = torch.zeros(B * stride_b, self.d_mem, device=device)
        S = torch.full((B * stride_b, 2), -1e4, device=device)
        S_valid = torch.zeros((B * stride_b, 1), dtype=torch.bool, device=device)

        b_all = packed["b_idx"].to(device, non_blocking=True)
        o_all = packed["o_idx"].to(device, non_blocking=True)
        s_all = packed["s_idx"].to(device, non_blocking=True)
        d_all = packed["d_idx"].to(device, non_blocking=True)
        v_all = packed["valid"].to(device, non_blocking=True)
        xe_all = packed["Xe"].to(device, non_blocking=True)
        goss_map = packed["gossip_by_interval"]

        flat_s_all = (b_all * stride_b + o_all * stride_o + s_all).contiguous()
        flat_d_all = (b_all * stride_b + o_all * stride_o + d_all).contiguous()

        pkt_outs: List[torch.Tensor] = []
        dev_outs: List[torch.Tensor] = []
        do_chunk_bwd = train_loss_args is not None
        if do_chunk_bwd:
            ye_all_t, ymal_all_t, yatk_all_t, pw_tensors = train_loss_args
            total_valid = max(int(ye_all_t.numel()), 1)
            lbl_ptr = 0
            total_loss_val = 0.0

        for start in range(0, N, tbptt):
            end = min(start + tbptt, N)
            L = end - start

            g_entry = goss_map.get(start)
            if g_entry is not None:
                gb, gs, gd, gip = (t.to(device, non_blocking=True) for t in g_entry)
                gsf = gb * stride_b + gs * stride_o + gip
                gdf = gb * stride_b + gd * stride_o + gip
                with torch.no_grad():
                    s_mem = H.index_select(0, gsf)
                    has_mem = s_mem.abs().sum(dim=-1, keepdim=True) > 1e-6
                    local_score = self.dev_cls(s_mem)
                    prev_s = S.index_select(0, gsf)
                    prev_v = S_valid.index_select(0, gsf)
                    src_score = torch.where(prev_v, torch.maximum(local_score, prev_s), local_score)
                    src_has = has_mem | prev_v
                    dst_s = S.index_select(0, gdf)
                    dst_v = S_valid.index_select(0, gdf)
                    fused = torch.where(src_has, torch.where(dst_v, 0.5 * dst_s + 0.5 * src_score, src_score), dst_s)
                    S.index_copy_(0, gdf, fused)
                    S_valid.index_copy_(0, gdf, dst_v | src_has)

            fs_c = flat_s_all[start:end]
            fd_c = flat_d_all[start:end]
            both = torch.cat((fs_c.reshape(-1), fd_c.reshape(-1)))
            uniq, inv = torch.unique(both, return_inverse=True)
            n_pkt_idx = fs_c.numel()
            ls = inv[:n_pkt_idx].view(L, -1)
            ld = inv[n_pkt_idx:].view(L, -1)

            H_sub = H.index_select(0, uniq).detach()
            S_sub = S.index_select(0, uniq).detach()
            SV_sub = S_valid.index_select(0, uniq).clone()

            hs_buf, hd_buf, dsf_buf, ddf_buf = [], [], [], []
            for i in range(L):
                fi_s = ls[i]
                fi_d = ld[i]
                xei = xe_all[start + i]
                h_s = H_sub.index_select(0, fi_s)
                h_d = H_sub.index_select(0, fi_d)
                h_s_new, h_d_new = self.updater(xei, h_s, h_d)

                ds = self.dev_cls(h_s_new)
                dd = self.dev_cls(h_d_new)
                sv_s = SV_sub.index_select(0, fi_s)
                sv_d = SV_sub.index_select(0, fi_d)
                ds_f = torch.where(sv_s, 0.5 * ds + 0.5 * S_sub.index_select(0, fi_s), ds)
                dd_f = torch.where(sv_d, 0.5 * dd + 0.5 * S_sub.index_select(0, fi_d), dd)

                H_sub[fi_s] = h_s_new
                H_sub[fi_d] = h_d_new
                with torch.no_grad():
                    S_sub[fi_s] = ds_f.detach()
                    S_sub[fi_d] = dd_f.detach()
                    SV_sub[fi_s] = True
                    SV_sub[fi_d] = True
                hs_buf.append(h_s_new)
                hd_buf.append(h_d_new)
                dsf_buf.append(ds_f)
                ddf_buf.append(dd_f)

            vm = v_all[start:end]
            HS = torch.stack(hs_buf, dim=0)[vm]
            HD = torch.stack(hd_buf, dim=0)[vm]
            XE = xe_all[start:end][vm]
            m_cnt = HS.shape[0]
            if m_cnt > 0:
                p_c = self.pkt_cls(torch.cat((HS, HD, XE), dim=-1)).reshape(-1)
                DSF = torch.stack(dsf_buf, dim=0)[vm]
                DDF = torch.stack(ddf_buf, dim=0)[vm]
                d_c = torch.stack((DSF, DDF), dim=1).reshape(-1, 2)
                if do_chunk_bwd:
                    pw_pkt, pw_mal, pw_atk = pw_tensors
                    ye_c = ye_all_t[lbl_ptr : lbl_ptr + m_cnt]
                    ymal_c = ymal_all_t[2 * lbl_ptr : 2 * (lbl_ptr + m_cnt)]
                    yatk_c = yatk_all_t[2 * lbl_ptr : 2 * (lbl_ptr + m_cnt)]
                    lbl_ptr += m_cnt
                    weight = m_cnt / total_valid
                    chunk_loss = weight * (
                        F.binary_cross_entropy_with_logits(p_c, ye_c, pos_weight=pw_pkt)
                        + F.binary_cross_entropy_with_logits(d_c[:, 0], ymal_c, pos_weight=pw_mal)
                        + F.binary_cross_entropy_with_logits(d_c[:, 1], yatk_c, pos_weight=pw_atk)
                    )
                    chunk_loss.backward()
                    total_loss_val += float(chunk_loss.item())
                else:
                    pkt_outs.append(p_c)
                    dev_outs.append(d_c)

            with torch.no_grad():
                H.index_copy_(0, uniq, H_sub.detach())
                S.index_copy_(0, uniq, S_sub.detach())
                S_valid.index_copy_(0, uniq, SV_sub)

        if do_chunk_bwd:
            return torch.tensor(total_loss_val, device=device), torch.empty(0, 2, device=device)
        if pkt_outs:
            return torch.cat(pkt_outs, dim=0), torch.cat(dev_outs, dim=0)
        return torch.empty(0, device=device), torch.empty(0, 2, device=device)


# ── Pure-PyTorch Masked Autoregressive Flow (Papamakarios et al., 2017) ──────

class _MaskedLinear(nn.Linear):
    def __init__(self, in_features: int, out_features: int, mask: torch.Tensor):
        super().__init__(in_features, out_features)
        self.register_buffer("mask", mask)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return F.linear(x, self.weight * self.mask, self.bias)


class _MADE(nn.Module):
    """Masked Autoencoder for Distribution Estimation (predicts shift & log_scale)."""

    def __init__(self, dim: int, hidden_dim: int, num_blocks: int = 2):
        super().__init__()
        self.dim = dim
        in_deg = torch.arange(1, dim + 1)
        layers: List[nn.Module] = []
        prev_deg = in_deg
        for _ in range(num_blocks):
            h_deg = torch.arange(hidden_dim) % max(dim - 1, 1) + 1
            mask = (h_deg.unsqueeze(1) >= prev_deg.unsqueeze(0)).float()
            layers.append(_MaskedLinear(len(prev_deg), hidden_dim, mask))
            layers.append(nn.ReLU())
            prev_deg = h_deg

        # Output 2*dim: [shift (dim), log_scale (dim)] strictly autoregressive (<)
        out_deg = torch.cat([in_deg, in_deg], dim=0)
        out_mask = (out_deg.unsqueeze(1) > prev_deg.unsqueeze(0)).float()
        out_lin = _MaskedLinear(len(prev_deg), 2 * dim, out_mask)
        # Near-identity initialization for stable flow training
        nn.init.zeros_(out_lin.weight)
        nn.init.zeros_(out_lin.bias)
        layers.append(out_lin)
        self.net = nn.Sequential(*layers)

    def forward(self, x: torch.Tensor) -> Tuple[torch.Tensor, torch.Tensor]:
        out = self.net(x)
        shift, log_scale = out.chunk(2, dim=-1)
        log_scale = torch.clamp(log_scale, -5.0, 3.0)
        return shift, log_scale


class MaskedAutoregressiveFlow(nn.Module):
    """4-layer Masked Autoregressive Flow with exact differentiable log_prob(x)."""

    def __init__(self, dim: int = 32, hidden_dim: int = 64, num_layers: int = 4, num_blocks: int = 2):
        super().__init__()
        self.dim = dim
        self.mades = nn.ModuleList([_MADE(dim, hidden_dim, num_blocks) for _ in range(num_layers)])
        self.register_buffer("mean", torch.zeros(dim))
        self.register_buffer("std", torch.ones(dim))
        # Alternating reversal permutations between MAF layers
        perms = []
        for i in range(num_layers):
            if i % 2 == 0:
                perms.append(torch.arange(dim))
            else:
                perms.append(torch.arange(dim - 1, -1, -1))
        self.register_buffer("perms", torch.stack(perms, dim=0))

    def set_normalization(self, data: torch.Tensor) -> None:
        self.mean.copy_(data.mean(dim=0))
        self.std.copy_(data.std(dim=0).clamp(min=1e-4))

    def log_prob(self, x: torch.Tensor) -> torch.Tensor:
        """Compute exact log density log p(x) — fully differentiable wrt x."""
        u = (x - self.mean) / self.std
        log_det = -torch.log(self.std).sum().expand(x.shape[0]).clone()
        for idx, made in enumerate(self.mades):
            u = u[:, self.perms[idx]]
            shift, log_scale = made(u)
            u = (u - shift) * torch.exp(-log_scale)
            log_det = log_det - log_scale.sum(dim=-1)
        # Standard Gaussian base distribution
        base_log_prob = -0.5 * (u.pow(2) + math.log(2.0 * math.pi)).sum(dim=-1)
        return base_log_prob + log_det


def count_parameters(model: nn.Module) -> int:
    return sum(p.numel() for p in model.parameters() if p.requires_grad)
