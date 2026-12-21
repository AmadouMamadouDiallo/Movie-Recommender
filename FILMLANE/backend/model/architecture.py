import argparse
import sys
import torch
import torch.nn as nn
import torch.nn.functional as F


# ==========================================
# 1. DÉFINITION DES TOURS
# ==========================================
class AttentionSeedTower(nn.Module):
    def __init__(
        self,
        num_items: int,
        feat_dim: int,
        embed_dim: int = 128,
        output_dim: int = 128,
        num_heads: int = 4,
        dropout: float = 0.15,
    ):
        super().__init__()
        self.item_embedding = nn.Embedding(num_items, embed_dim, padding_idx=0)
        self.feat_projection = nn.Linear(feat_dim, embed_dim, bias=False)
        self.input_norm = nn.LayerNorm(embed_dim)
        self.emb_dropout = nn.Dropout(dropout)

        self.attention_block = nn.TransformerEncoderLayer(
            d_model=embed_dim,
            nhead=num_heads,
            dim_feedforward=embed_dim * 2,
            dropout=dropout,
            activation="gelu",
            batch_first=True,
            norm_first=True,
        )

        self.mlp = nn.Sequential(
            nn.Linear(embed_dim, embed_dim * 2),
            nn.BatchNorm1d(embed_dim * 2),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(embed_dim * 2, output_dim),
        )

    def forward(self, item_ids, item_feats, ratings, padding_mask):
        e_id = self.item_embedding(item_ids)
        e_feat = self.feat_projection(item_feats)

        x = (e_id + e_feat) * ratings.unsqueeze(-1)
        x = self.emb_dropout(self.input_norm(x))

        attn_out = self.attention_block(x, src_key_padding_mask=padding_mask)

        valid_mask = (~padding_mask).unsqueeze(-1).float()
        summed = (attn_out * valid_mask).sum(dim=1)
        counts = valid_mask.sum(dim=1).clamp(min=1.0)
        pooled = summed / counts

        z_seed = self.mlp(pooled)
        return F.normalize(z_seed, p=2, dim=-1)


class CandidateTower(nn.Module):
    def __init__(
        self,
        num_items: int,
        feat_dim: int,
        embed_dim: int = 128,
        output_dim: int = 128,
        dropout: float = 0.15,
    ):
        super().__init__()
        self.item_embedding = nn.Embedding(num_items, embed_dim, padding_idx=0)
        self.feat_projection = nn.Linear(feat_dim, embed_dim, bias=False)
        self.input_norm = nn.LayerNorm(embed_dim)
        self.emb_dropout = nn.Dropout(dropout)

        self.mlp = nn.Sequential(
            nn.Linear(embed_dim, embed_dim * 2),
            nn.BatchNorm1d(embed_dim * 2),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(embed_dim * 2, output_dim),
        )

    def forward(self, item_ids, item_feats):
        e_id = self.item_embedding(item_ids)
        e_feat = self.feat_projection(item_feats)

        x = self.emb_dropout(self.input_norm(e_id + e_feat))
        z_cand = self.mlp(x)
        return F.normalize(z_cand, p=2, dim=-1)


class TwoTowerRecommender(nn.Module):
    def __init__(self, num_items: int, feat_dim: int, embed_dim: int = 128, output_dim: int = 128):
        super().__init__()
        self.seed_tower = AttentionSeedTower(num_items, feat_dim, embed_dim, output_dim)
        self.candidate_tower = CandidateTower(num_items, feat_dim, embed_dim, output_dim)


# ==========================================
# 4. SETRANK RERANKER (TOP-100 -> TOP-10)
# ==========================================

class SetRankReranker(nn.Module):
    def __init__(
        self,
        embed_dim: int = 128,
        num_heads: int = 4,
        num_layers: int = 2,
        dropout: float = 0.15,
    ):
        super().__init__()
        self.cand_in_proj = nn.Sequential(
            nn.Linear(embed_dim + 2, embed_dim),
            nn.LayerNorm(embed_dim),
            nn.GELU(),
        )
        self.seed_in_proj = nn.Sequential(
            nn.Linear(embed_dim, embed_dim),
            nn.LayerNorm(embed_dim),
        )
        self.cross_attn = nn.MultiheadAttention(
            embed_dim=embed_dim,
            num_heads=num_heads,
            dropout=dropout,
            batch_first=True,
        )
        self.cross_norm = nn.LayerNorm(embed_dim)

        encoder_layer = nn.TransformerEncoderLayer(
            d_model=embed_dim,
            nhead=num_heads,
            dim_feedforward=embed_dim * 2,
            dropout=dropout,
            activation="gelu",
            batch_first=True,
            norm_first=True,
        )
        self.set_transformer = nn.TransformerEncoder(encoder_layer, num_layers=num_layers)

        self.score_head = nn.Sequential(
            nn.Linear(embed_dim, embed_dim // 2),
            nn.GELU(),
            nn.Dropout(dropout),
            nn.Linear(embed_dim // 2, 1),
        )

    def forward(
        self,
        cand_embeds: torch.Tensor,       # [B, 100, 128]
        retrieval_scores: torch.Tensor,  # [B, 100]
        cand_log_pop: torch.Tensor,      # [B, 100]
        seed_item_embeds: torch.Tensor,  # [B, L, 128]
        seed_ratings: torch.Tensor,      # [B, L]
        seed_padding_mask: torch.Tensor, # [B, L]
    ) -> torch.Tensor:
        extra_feats = torch.stack([retrieval_scores, cand_log_pop], dim=-1)
        h_cand = self.cand_in_proj(torch.cat([cand_embeds, extra_feats], dim=-1))
        h_seed = self.seed_in_proj(seed_item_embeds) * seed_ratings.unsqueeze(-1)

        attn_out, _ = self.cross_attn(
            query=h_cand,
            key=h_seed,
            value=h_seed,
            key_padding_mask=seed_padding_mask,
        )
        h_cand = self.cross_norm(h_cand + attn_out)
        h_set = self.set_transformer(h_cand)
        return self.score_head(h_set).squeeze(-1)


# ==========================================
# 2. MOTEUR D'INFÉRENCE
