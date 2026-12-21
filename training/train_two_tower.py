import ast
import gc
import json
import math
import os
import random
import urllib.error
import urllib.request
from functools import partial

import numpy as np
import pandas as pd
import torch
import torch.nn as nn
import torch.nn.functional as F
from sklearn.preprocessing import MultiLabelBinarizer, OneHotEncoder
from torch.utils.data import DataLoader, Dataset


# ==========================================
# 1. EMBEDDINGS SÉMANTIQUES & PRÉTRAITEMENT
# ==========================================
def compute_nomic_embeddings(
    descriptions: list[str],
    cache_path: str,
    model_name: str = "nomic-embed-text:latest", # À adapter au modèle que vous utilisez
    batch_size: int = 128,
    ollama_url: str = "VOTRE ADRESSE ICI", # Adresse (et port) du serveur pour les appels API
) -> np.ndarray:
    """Calcule les embeddings Nomic via Ollama par lots, avec cache sur disque."""
    if os.path.exists(cache_path):
        cached = np.load(cache_path)
        if cached.shape[0] == len(descriptions):
            print(f"Embeddings sémantiques chargés depuis le cache : {cache_path} {cached.shape}")
            return cached

    print(f"Calcul des embeddings sémantiques ({len(descriptions)} films) via Ollama ({model_name})...")
    all_embeddings = []

    formatted_texts = [
        f"search_document: {text.strip()}"
        if isinstance(text, str) and text.strip()
        else "search_document: No description available."
        for text in descriptions
    ]

    for start in range(0, len(formatted_texts), batch_size):
        batch_texts = formatted_texts[start : start + batch_size]
        payload = json.dumps({"model": model_name, "input": batch_texts}).encode("utf-8")
        req = urllib.request.Request(
            ollama_url,
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                result = json.loads(resp.read().decode("utf-8"))
                all_embeddings.extend(result["embeddings"])
        except urllib.error.URLError as e:
            raise RuntimeError(
                f"Impossible de joindre Ollama sur {ollama_url}. "
                f"Vérifiez qu'Ollama est démarré en arrière-plan. Détail : {e}"
            )

    emb_array = np.array(all_embeddings, dtype=np.float32)
    norms = np.linalg.norm(emb_array, axis=1, keepdims=True)
    emb_array = emb_array / np.maximum(norms, 1e-10)

    np.save(cache_path, emb_array)
    print(f"Embeddings sauvegardés dans {cache_path} {emb_array.shape}")
    return emb_array


def load_and_preprocess_data(data_dir: str = "./netflix dataset", use_full_dataset: bool = True):
    ratings_file = "ratings.csv" if use_full_dataset else "ratings_small.csv"
    links_file = "links.csv" if use_full_dataset else "links_small.csv"

    print(f"Chargement de {ratings_file} et {links_file}...")
    ratings = pd.read_csv(f"{data_dir}/{ratings_file}")
    links = pd.read_csv(f"{data_dir}/{links_file}").dropna(subset=["tmdbId"])
    links["tmdbId"] = links["tmdbId"].astype(int)

    meta = pd.read_csv(f"{data_dir}/movies_metadata.csv", low_memory=False)
    keywords = pd.read_csv(f"{data_dir}/keywords.csv")

    meta = meta[pd.to_numeric(meta["id"], errors="coerce").notnull()].copy()
    meta["id"] = meta["id"].astype(int)
    meta = meta.drop_duplicates(subset=["id"])

    keywords["id"] = keywords["id"].astype(int)
    keywords = keywords.drop_duplicates(subset=["id"])

    movies = links.merge(
        meta[["id", "title", "genres", "original_language", "overview", "release_date"]],
        left_on="tmdbId",
        right_on="id",
    )
    movies = movies.merge(keywords[["id", "keywords"]], on="id")

    valid_movie_ids = set(movies["movieId"])
    ratings = ratings[ratings["movieId"].isin(valid_movie_ids)].copy()
    movies = (
        movies[movies["movieId"].isin(set(ratings["movieId"]))]
        .copy()
        .reset_index(drop=True)
    )

    movies["item_idx"] = np.arange(1, len(movies) + 1)
    movie_id_to_idx = dict(zip(movies["movieId"], movies["item_idx"]))
    ratings["item_idx"] = ratings["movieId"].map(movie_id_to_idx)

    def parse_names(val):
        try:
            return [d["name"] for d in ast.literal_eval(val)]
        except Exception:
            return []

    genres_lists = movies["genres"].apply(parse_names)
    kw_lists = movies["keywords"].apply(parse_names)

    # 1. Genres (Multi-hot)
    mlb_genres = MultiLabelBinarizer()
    genres_feat = mlb_genres.fit_transform(genres_lists)

    # 2. Mots-clés (Top 500, multi-hot)
    top_kw = pd.Series([k for sub in kw_lists for k in sub]).value_counts().head(500).index
    kw_lists_filtered = kw_lists.apply(lambda lst: [k for k in lst if k in top_kw])
    mlb_kw = MultiLabelBinarizer()
    keywords_feat = mlb_kw.fit_transform(kw_lists_filtered)

    # 3. Langue originale (one-hot)
    ohe_lang = OneHotEncoder(sparse_output=False, handle_unknown="ignore")
    lang_feat = ohe_lang.fit_transform(movies[["original_language"]].fillna("unknown"))

    # 4. Texte descriptif complet pour Nomic-Embed-Text (768 dims)
    rich_descriptions = []
    for title, g_list, k_list, lang, overview in zip(
        movies["title"].fillna("Unknown"),
        genres_lists,
        kw_lists,
        movies["original_language"].fillna("unknown"),
        movies["overview"].fillna(""),
    ):
        g_str = ", ".join(g_list) if g_list else "None"
        k_str = ", ".join(k_list[:15]) if k_list else "None"
        ov_str = (
            overview.strip()
            if isinstance(overview, str) and overview.strip()
            else "No overview available."
        )
        rich_descriptions.append(
            f"Title: {title}. Genres: {g_str}. Keywords: {k_str}. Original language: {lang}. Overview: {ov_str}"
        )

    cache_suffix = "full" if use_full_dataset else "small"
    cache_file = os.path.join(data_dir, f"rich_nomic_{cache_suffix}.npy")
    nomic_feat = compute_nomic_embeddings(rich_descriptions, cache_path=cache_file)

    # 5. Année de sortie normalisée
    years = pd.to_datetime(movies["release_date"], errors="coerce").dt.year
    years_filled = years.fillna(years.median())
    year_feat = ((years_filled - 1900.0) / 120.0).values.reshape(-1, 1).astype(np.float32)

    raw_item_features = np.hstack(
        [genres_feat, keywords_feat, lang_feat, nomic_feat, year_feat]
    ).astype(np.float32)
    padded_item_features = np.vstack(
        [
            np.zeros((1, raw_item_features.shape[1]), dtype=np.float32),
            raw_item_features,
        ]
    )
    item_features_tensor = torch.tensor(padded_item_features)

    # 6. Découpage stratifié sans fuite : 70% Base Train | 10% Rerank Train | 10% Val | 10% Test
    print("Découpage stratifié par utilisateur (70% Base / 10% Rerank / 10% Val / 10% Test)...")
    ratings = ratings.sample(frac=1.0, random_state=42).reset_index(drop=True)
    user_pos = ratings.groupby("userId").cumcount()
    user_len = ratings.groupby("userId")["userId"].transform("count")
    rel_pos = user_pos / user_len

    base_train_df = ratings[rel_pos < 0.70].copy()
    rerank_train_df = ratings[(rel_pos >= 0.70) & (rel_pos < 0.80)].copy()
    val_df = ratings[(rel_pos >= 0.80) & (rel_pos < 0.90)].copy()
    test_df = ratings[rel_pos >= 0.90].copy()

    num_items = len(movies) + 1
    item_counts = torch.zeros(num_items, dtype=torch.float32)
    counts = pd.concat([base_train_df, rerank_train_df])["item_idx"].value_counts()
    for idx, count in counts.items():
        item_counts[idx] = float(count)

    movies_catalog = movies[["item_idx", "movieId", "tmdbId", "title"]].copy()
    return (
        base_train_df,
        rerank_train_df,
        val_df,
        test_df,
        item_features_tensor,
        item_counts,
        num_items,
        movies_catalog,
    )


# ==========================================
# 2. DATASETS TWO-TOWER & COLLATE
# ==========================================
class TrainTwoTowerDataset(Dataset):
    def __init__(self, ratings_df: pd.DataFrame, max_seeds: int = 20, samples_per_user: int = 3):
        self.max_seeds = max_seeds
        self.samples_per_user = samples_per_user
        self.user_groups = []

        liked_df = ratings_df[ratings_df["rating"] >= 3.5]

        for _, group in liked_df.groupby("userId"):
            positives = group[group["rating"] >= 4.0]
            if len(positives) >= 1 and len(group) >= 2:
                self.user_groups.append(
                    {
                        "all_items": group["item_idx"].tolist(),
                        "all_ratings": ((group["rating"] - 3.0) / 2.0).tolist(),
                        "pos_items": positives["item_idx"].tolist(),
                    }
                )

    def __len__(self):
        return len(self.user_groups) * self.samples_per_user

    def __getitem__(self, idx):
        user_data = self.user_groups[idx % len(self.user_groups)]
        target_item = random.choice(user_data["pos_items"])

        candidates = [
            (item, r)
            for item, r in zip(user_data["all_items"], user_data["all_ratings"])
            if item != target_item
        ]
        num_seeds = random.randint(1, min(self.max_seeds, len(candidates)))
        sampled_seeds = random.sample(candidates, num_seeds)

        return {
            "seed_items": torch.tensor([x[0] for x in sampled_seeds], dtype=torch.long),
            "seed_ratings": torch.tensor([x[1] for x in sampled_seeds], dtype=torch.float32),
            "target_item": torch.tensor(target_item, dtype=torch.long),
        }


def collate_train_two_tower(batch, item_features_tensor: torch.Tensor):
    device = item_features_tensor.device
    batch_size = len(batch)
    max_len = max(len(x["seed_items"]) for x in batch)

    seed_ids = torch.zeros((batch_size, max_len), dtype=torch.long, device=device)
    seed_ratings = torch.zeros((batch_size, max_len), dtype=torch.float32, device=device)
    padding_mask = torch.ones((batch_size, max_len), dtype=torch.bool, device=device)
    target_ids = torch.zeros(batch_size, dtype=torch.long, device=device)

    for i, item in enumerate(batch):
        length = len(item["seed_items"])
        seed_ids[i, :length] = item["seed_items"].to(device)
        seed_ratings[i, :length] = item["seed_ratings"].to(device)
        padding_mask[i, :length] = False
        target_ids[i] = item["target_item"].to(device)

    seed_feats = item_features_tensor[seed_ids]
    target_feats = item_features_tensor[target_ids]

    return seed_ids, seed_feats, seed_ratings, padding_mask, target_ids, target_feats


class EvalTwoTowerDataset(Dataset):
    def __init__(self, history_df: pd.DataFrame, eval_df: pd.DataFrame, max_seeds: int = 20):
        self.samples = []

        if "timestamp" in history_df.columns:
            history_sorted = history_df.sort_values("timestamp", ascending=False)
        else:
            history_sorted = history_df

        train_history = {}
        for user_id, group in history_sorted.groupby("userId"):
            all_seen = group["item_idx"].tolist()
            liked = group[group["rating"] >= 3.5]
            if len(liked) == 0:
                continue
            train_history[user_id] = {
                "seed_items": liked["item_idx"].tolist()[:max_seeds],
                "seed_ratings": ((liked["rating"] - 3.0) / 2.0).tolist()[:max_seeds],
                "all_seen": all_seen,
            }

        for user_id, group in eval_df.groupby("userId"):
            if user_id not in train_history:
                continue
            positives = group[group["rating"] >= 4.0]
            if len(positives) == 0:
                continue

            hist = train_history[user_id]
            self.samples.append(
                {
                    "seed_items": torch.tensor(hist["seed_items"], dtype=torch.long),
                    "seed_ratings": torch.tensor(hist["seed_ratings"], dtype=torch.float32),
                    "target_items": positives["item_idx"].tolist(),
                    "all_seen": torch.tensor(hist["all_seen"], dtype=torch.long),
                }
            )

    def __len__(self):
        return len(self.samples)

    def __getitem__(self, idx):
        return self.samples[idx]


def collate_eval_two_tower(batch, item_features_tensor: torch.Tensor):
    device = item_features_tensor.device
    batch_size = len(batch)
    max_len = max(len(x["seed_items"]) for x in batch)

    seed_ids = torch.zeros((batch_size, max_len), dtype=torch.long, device=device)
    seed_ratings = torch.zeros((batch_size, max_len), dtype=torch.float32, device=device)
    padding_mask = torch.ones((batch_size, max_len), dtype=torch.bool, device=device)
    seen_list = []
    targets_list = []

    for i, item in enumerate(batch):
        length = len(item["seed_items"])
        seed_ids[i, :length] = item["seed_items"].to(device)
        seed_ratings[i, :length] = item["seed_ratings"].to(device)
        padding_mask[i, :length] = False
        seen_list.append(item["all_seen"].to(device))
        targets_list.append(set(item["target_items"]))

    seed_feats = item_features_tensor[seed_ids]
    return seed_ids, seed_feats, seed_ratings, padding_mask, targets_list, seen_list


# ==========================================
# 3. ARCHITECTURE TWO-TOWER & PERTE LOG-Q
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
        if self.training:
            drop_mask = (torch.rand(item_ids.shape, device=item_ids.device) < 0.05) & (~padding_mask)
            item_ids = item_ids.masked_fill(drop_mask, 0)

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
        if self.training:
            drop_mask = torch.rand(item_ids.shape, device=item_ids.device) < 0.20
            item_ids = item_ids.masked_fill(drop_mask, 0)

        e_id = self.item_embedding(item_ids)
        e_feat = self.feat_projection(item_feats)

        x = self.emb_dropout(self.input_norm(e_id + e_feat))
        z_cand = self.mlp(x)
        return F.normalize(z_cand, p=2, dim=-1)


class TwoTowerRecommender(nn.Module):
    def __init__(
        self,
        num_items: int,
        feat_dim: int,
        embed_dim: int = 128,
        output_dim: int = 128,
        dropout: float = 0.15,
    ):
        super().__init__()
        self.seed_tower = AttentionSeedTower(
            num_items, feat_dim, embed_dim, output_dim, dropout=dropout
        )
        self.candidate_tower = CandidateTower(
            num_items, feat_dim, embed_dim, output_dim, dropout=dropout
        )

    def forward(
        self, seed_ids, seed_feats, seed_ratings, padding_mask, target_ids, target_feats
    ):
        z_seed = self.seed_tower(seed_ids, seed_feats, seed_ratings, padding_mask)
        z_cand = self.candidate_tower(target_ids, target_feats)
        return z_seed, z_cand


class InBatchLogQ(nn.Module):
    def __init__(
        self,
        total_item_count_tensor: torch.Tensor,
        temperature: float = 0.07,
        log_q_weight: float = 1.2,
    ):
        super().__init__()
        self.temperature = temperature
        self.log_q_weight = log_q_weight
        total_interactions = total_item_count_tensor.sum()
        q_j = total_item_count_tensor / total_interactions
        self.register_buffer("log_q", torch.log(q_j + 1e-10))

    def forward(
        self,
        seed_embeds: torch.Tensor,
        cand_embeds: torch.Tensor,
        batch_item_ids: torch.Tensor,
        hard_neg_embeds: torch.Tensor = None,
        hard_neg_ids: torch.Tensor = None,
    ) -> torch.Tensor:
        logits = torch.matmul(seed_embeds, cand_embeds.T) / self.temperature
        corrected_logits = logits - self.log_q_weight * self.log_q[batch_item_ids].unsqueeze(0)

        if hard_neg_embeds is not None and hard_neg_ids is not None:
            hard_logits = torch.matmul(seed_embeds, hard_neg_embeds.T) / self.temperature
            corrected_hard_logits = (
                hard_logits - self.log_q_weight * self.log_q[hard_neg_ids].unsqueeze(0)
            )

            collision_mask = batch_item_ids.unsqueeze(1) == hard_neg_ids.unsqueeze(0)
            corrected_hard_logits = corrected_hard_logits.masked_fill(collision_mask, -1e9)

            corrected_logits = torch.cat([corrected_logits, corrected_hard_logits], dim=1)

        targets = torch.arange(seed_embeds.size(0), device=seed_embeds.device)
        return F.cross_entropy(corrected_logits, targets)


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


def listwise_attention_rank_loss(
    logits: torch.Tensor,  # [B, 100]
    labels: torch.Tensor,  # [B, 100]
    temperature: float = 1.0,
) -> torch.Tensor:
    pos_counts = labels.sum(dim=-1, keepdim=True)
    valid_mask = pos_counts.squeeze(-1) > 0
    if not valid_mask.any():
        return logits.sum() * 0.0

    valid_logits = logits[valid_mask] / temperature
    valid_labels = labels[valid_mask]
    target_probs = valid_labels / pos_counts[valid_mask]
    log_pred_probs = F.log_softmax(valid_logits, dim=-1)
    return -(target_probs * log_pred_probs).sum(dim=-1).mean()


@torch.no_grad()
def build_top_k_rerank_dataset(
    two_tower_model,
    eval_loader,
    item_features_tensor: torch.Tensor,
    item_counts: torch.Tensor,
    num_items: int,
    device: torch.device,
    top_k_retrieval: int = 100,
    keep_empty_lists: bool = False,
):
    two_tower_model.eval()
    all_item_ids = torch.arange(1, num_items, device=device)
    catalog_embeds = two_tower_model.candidate_tower(all_item_ids, item_features_tensor[1:])

    log_pop = torch.log1p(item_counts.to(device))
    log_pop = log_pop / log_pop.max().clamp(min=1e-6)

    samples = []
    for seed_ids, seed_feats, seed_ratings, padding_mask, targets_list, seen_list in eval_loader:
        z_seed = two_tower_model.seed_tower(seed_ids, seed_feats, seed_ratings, padding_mask)
        scores = torch.matmul(z_seed, catalog_embeds.T)

        for i in range(seed_ids.size(0)):
            scores[i, seen_list[i] - 1] = -1e9

        top_scores, top_indices = torch.topk(scores, k=top_k_retrieval, dim=-1)
        top_movie_ids = top_indices + 1

        for i in range(seed_ids.size(0)):
            cand_ids_i = top_movie_ids[i]
            targets_i = targets_list[i]
            labels_i = torch.tensor(
                [1.0 if int(m_id) in targets_i else 0.0 for m_id in cand_ids_i.tolist()],
                dtype=torch.uint8,  # 1 octet au lieu de 4
            )
            if not keep_empty_lists and labels_i.sum() == 0:
                continue

            valid_len = int((~padding_mask[i]).sum().item())
            samples.append(
                {
                    "cand_ids": cand_ids_i.to(torch.int32).cpu(),
                    "retrieval_scores": top_scores[i].half().cpu(),          # float16 (2x plus léger)
                    "cand_log_pop": log_pop[cand_ids_i].half().cpu(),        # float16 (2x plus léger)
                    "seed_ids": seed_ids[i, :valid_len].to(torch.int32).cpu(),  # IDs au lieu des embeddings
                    "seed_ratings": seed_ratings[i, :valid_len].half().cpu(),
                    "labels": labels_i,
                    "total_user_targets": len(targets_i),
                }
            )

    return samples, catalog_embeds.cpu()


class TopKListDataset(Dataset):
    def __init__(self, samples: list[dict]):
        self.samples = samples

    def __len__(self):
        return len(self.samples)

    def __getitem__(self, idx):
        return self.samples[idx]


def collate_topk_batch(batch, catalog_embeds_gpu: torch.Tensor):
    device = catalog_embeds_gpu.device
    B = len(batch)
    max_L = max(x["seed_ids"].size(0) for x in batch)
    D = catalog_embeds_gpu.size(1)

    cand_ids = torch.stack([x["cand_ids"] for x in batch]).long().to(device)
    cand_embeds = catalog_embeds_gpu[cand_ids - 1]
    retrieval_scores = torch.stack([x["retrieval_scores"] for x in batch]).float().to(device)
    cand_log_pop = torch.stack([x["cand_log_pop"] for x in batch]).float().to(device)
    labels = torch.stack([x["labels"] for x in batch]).float().to(device)
    total_targets = [x["total_user_targets"] for x in batch]

    seed_embeds = torch.zeros((B, max_L, D), dtype=torch.float32, device=device)
    seed_ratings = torch.zeros((B, max_L), dtype=torch.float32, device=device)
    seed_padding_mask = torch.ones((B, max_L), dtype=torch.bool, device=device)

    for i, item in enumerate(batch):
        s_ids = item["seed_ids"].long().to(device)
        L = s_ids.size(0)
        seed_embeds[i, :L] = catalog_embeds_gpu[s_ids - 1]
        seed_ratings[i, :L] = item["seed_ratings"].float().to(device)
        seed_padding_mask[i, :L] = False

    return (
        cand_embeds,
        retrieval_scores,
        cand_log_pop,
        seed_embeds,
        seed_ratings,
        seed_padding_mask,
        labels,
        total_targets,
    )


@torch.no_grad()
def evaluate_reranker(reranker, loader, k: int = 10):
    reranker.eval()
    hr_b, rec_b, ndcg_b = 0.0, 0.0, 0.0
    hr_a, rec_a, ndcg_a = 0.0, 0.0, 0.0
    total = 0

    for (
        cand_embeds,
        retrieval_scores,
        cand_log_pop,
        seed_embeds,
        seed_ratings,
        seed_mask,
        labels,
        total_targets,
    ) in loader:
        rerank_scores = reranker(
            cand_embeds, retrieval_scores, cand_log_pop, seed_embeds, seed_ratings, seed_mask
        )

        for i in range(labels.size(0)):
            lbl = labels[i]
            n_pos_total = total_targets[i]
            if n_pos_total == 0:
                continue

            idcg = sum(1.0 / math.log2(r + 2) for r in range(min(n_pos_total, k)))

            # Avant reranking (ordre Two-Tower)
            top_b = torch.topk(retrieval_scores[i], k=k).indices
            hits_b = [r for r, idx in enumerate(top_b) if lbl[idx] > 0]
            if hits_b:
                hr_b += 1.0
            rec_b += len(hits_b) / min(n_pos_total, k)
            ndcg_b += sum(1.0 / math.log2(r + 2) for r in hits_b) / idcg

            # Après reranking (SetRank Top-100 -> Top-10)
            top_a = torch.topk(rerank_scores[i], k=k).indices
            hits_a = [r for r, idx in enumerate(top_a) if lbl[idx] > 0]
            if hits_a:
                hr_a += 1.0
            rec_a += len(hits_a) / min(n_pos_total, k)
            ndcg_a += sum(1.0 / math.log2(r + 2) for r in hits_a) / idcg
            total += 1

    denom = max(total, 1)
    return {
        "tt_hr10": hr_b / denom,
        "tt_recall10": rec_b / denom,
        "tt_ndcg10": ndcg_b / denom,
        "sr_hr10": hr_a / denom,
        "sr_recall10": rec_a / denom,
        "sr_ndcg10": ndcg_a / denom,
    }


# ==========================================
# 5. ÉVALUATION & PIPELINE COMPLET (TWO-TOWER + SETRANK)
# ==========================================
def evaluate_model(model, eval_loader, item_features_tensor, item_counts, num_items, device, k=100):
    model.eval()
    all_item_ids = torch.arange(1, num_items, device=device)
    all_item_feats = item_features_tensor[1:]
    item_counts_gpu = item_counts.to(device)

    with torch.no_grad():
        catalog_embeds = model.candidate_tower(all_item_ids, all_item_feats)

        hits, recall_sum, ndcg_sum, arp_sum, total = 0, 0.0, 0.0, 0.0, 0
        for seed_ids, seed_feats, seed_ratings, padding_mask, targets_list, seen_list in eval_loader:
            z_seed = model.seed_tower(seed_ids, seed_feats, seed_ratings, padding_mask)
            scores = torch.matmul(z_seed, catalog_embeds.T)

            for i in range(seed_ids.size(0)):
                scores[i, seen_list[i] - 1] = -1e9

            _, topk_indices = torch.topk(scores, k=k, dim=-1)
            topk_ids_tensor = topk_indices + 1

            batch_arp = item_counts_gpu[topk_ids_tensor].mean(dim=-1).sum().item()
            arp_sum += batch_arp

            topk_movie_ids = topk_ids_tensor.cpu().tolist()

            for preds, targets in zip(topk_movie_ids, targets_list):
                matched = [rank for rank, m_id in enumerate(preds) if m_id in targets]
                if matched:
                    hits += 1
                recall_sum += len(matched) / min(len(targets), k)

                dcg = sum(1.0 / math.log2(rank + 2) for rank in matched)
                idcg = sum(1.0 / math.log2(r + 2) for r in range(min(len(targets), k)))
                ndcg_sum += dcg / idcg
                total += 1

    return {
        "hr": hits / max(total, 1),
        "recall": recall_sum / max(total, 1),
        "ndcg": ndcg_sum / max(total, 1),
        "arp": arp_sum / max(total, 1),
    }


def train_pipeline(
    data_dir="./netflix dataset",
    use_full_dataset=True,
    epochs=12,
    rerank_epochs=15,
    batch_size=1024,
    lr=5e-4,
    embed_dim=128,
    output_dim=128,
    max_seeds=20,
    num_hard_negs=256,
    top_k_retrieval=100,
):
    use_cuda = torch.cuda.is_available()
    device = torch.device("cuda" if use_cuda else "cpu")
    device_name = torch.cuda.get_device_name(0) if use_cuda else "CPU"
    print(f"Entraînement démarré sur : {device_name}")

    (
        base_train_df,
        rerank_train_df,
        val_df,
        test_df,
        item_features_tensor,
        item_counts,
        num_items,
        movies_catalog,
    ) = load_and_preprocess_data(data_dir, use_full_dataset=use_full_dataset)
    item_features_tensor = item_features_tensor.to(device)

    train_collate_fn = partial(collate_train_two_tower, item_features_tensor=item_features_tensor)
    eval_collate_fn = partial(collate_eval_two_tower, item_features_tensor=item_features_tensor)

    # 1. DataLoaders Two-Tower
    train_loader = DataLoader(
        TrainTwoTowerDataset(base_train_df, max_seeds=max_seeds, samples_per_user=3),
        batch_size=batch_size,
        shuffle=True,
        collate_fn=train_collate_fn,
        drop_last=True,
        num_workers=0,
    )
    rerank_source_loader = DataLoader(
        EvalTwoTowerDataset(base_train_df, rerank_train_df, max_seeds=max_seeds),
        batch_size=batch_size,
        shuffle=False,
        collate_fn=eval_collate_fn,
        num_workers=0,
    )
    val_history_df = pd.concat([base_train_df, rerank_train_df], ignore_index=True)
    val_loader = DataLoader(
        EvalTwoTowerDataset(val_history_df, val_df, max_seeds=max_seeds),
        batch_size=batch_size,
        shuffle=False,
        collate_fn=eval_collate_fn,
        num_workers=0,
    )
    full_history_df = pd.concat([val_history_df, val_df], ignore_index=True)
    test_loader = DataLoader(
        EvalTwoTowerDataset(full_history_df, test_df, max_seeds=max_seeds),
        batch_size=batch_size,
        shuffle=False,
        collate_fn=eval_collate_fn,
        num_workers=0,
    )

    feat_dim = item_features_tensor.shape[1]
    print(f"Dimension des features items : {feat_dim} | Catalogue : {num_items - 1} films")

    # 2. Étape 1 : entraînement du retrieval Two-Tower
    model = TwoTowerRecommender(
        num_items=num_items,
        feat_dim=feat_dim,
        embed_dim=embed_dim,
        output_dim=output_dim,
        dropout=0.15,
    ).to(device)

    criterion = InBatchLogQ(item_counts.to(device), temperature=0.07)
    optimizer = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=1e-3, fused=use_cuda)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=epochs, eta_min=1e-5)

    epoch_idx, losses, hit_rate, recall, ndcg, arp = [], [], [], [], [], []
    sampling_weights = torch.pow(item_counts.to(device), 0.75)
    sampling_weights[0] = 0.0

    amp_dtype = torch.bfloat16 if (use_cuda and torch.cuda.is_bf16_supported()) else torch.float16
    best_val_recall100 = 0.0

    print("\n=== STAGE 1 : ENTRAÎNEMENT TWO-TOWER RETRIEVAL ===")
    for epoch in range(1, epochs + 1):
        model.train()
        total_loss = 0.0

        for (
            seed_ids,
            seed_feats,
            seed_ratings,
            padding_mask,
            target_ids,
            target_feats,
        ) in train_loader:
            optimizer.zero_grad(set_to_none=True)

            with torch.amp.autocast(device.type, dtype=amp_dtype, enabled=use_cuda):
                z_seed, z_cand = model(
                    seed_ids,
                    seed_feats,
                    seed_ratings,
                    padding_mask,
                    target_ids,
                    target_feats,
                )
                hard_neg_ids = torch.multinomial(
                    sampling_weights, num_hard_negs, replacement=False
                )
                hard_neg_feats = item_features_tensor[hard_neg_ids]
                z_hard_neg = model.candidate_tower(hard_neg_ids, hard_neg_feats)

                loss = criterion(z_seed, z_cand, target_ids, z_hard_neg, hard_neg_ids)

            loss.backward()
            optimizer.step()
            total_loss += loss.item()

        scheduler.step()
        avg_loss = total_loss / len(train_loader)

        metrics = evaluate_model(
            model, val_loader, item_features_tensor, item_counts, num_items, device, k=top_k_retrieval
        )
        print(
            f"Epoch {epoch:02d}/{epochs:02d} | Loss: {avg_loss:.4f} | "
            f"Val HR@{top_k_retrieval}: {metrics['hr']*100:.2f}% | Recall@{top_k_retrieval}: {metrics['recall']*100:.2f}% | "
            f"NDCG@{top_k_retrieval}: {metrics['ndcg']:.2f} | ARP@{top_k_retrieval}: {metrics['arp']:.0f}"
        )

        epoch_idx.append(epoch)
        losses.append(avg_loss)
        hit_rate.append(metrics["hr"])
        recall.append(metrics["recall"])
        ndcg.append(metrics["ndcg"])
        arp.append(metrics["arp"])

        if metrics["recall"] > best_val_recall100:
            best_val_recall100 = metrics["recall"]
            torch.save(model.state_dict(), "best_two_tower_model_2.pt")
            print(f"  -> Meilleur checkpoint Retrieval sauvegardé (Val Recall@{top_k_retrieval}: {best_val_recall100*100:.2f}%)")

    model.load_state_dict(torch.load("best_two_tower_model_2.pt", map_location=device, weights_only=True))

    # 3. Étape 2 : entraînement du reranker SetRank sur le Top-100
    print(f"\n=== STAGE 2 : EXTRACTION TOP-{top_k_retrieval} & ENTRAÎNEMENT SETRANK RERANKER ===")
    train_rr_samples, catalog_embeds_cpu = build_top_k_rerank_dataset(
        model,
        rerank_source_loader,
        item_features_tensor,
        item_counts,
        num_items,
        device,
        top_k_retrieval=top_k_retrieval,
        keep_empty_lists=False,
    )
    val_rr_samples, _ = build_top_k_rerank_dataset(
        model,
        val_loader,
        item_features_tensor,
        item_counts,
        num_items,
        device,
        top_k_retrieval=top_k_retrieval,
        keep_empty_lists=True,
    )
    test_rr_samples, _ = build_top_k_rerank_dataset(
        model,
        test_loader,
        item_features_tensor,
        item_counts,
        num_items,
        device,
        top_k_retrieval=top_k_retrieval,
        keep_empty_lists=True,
    )
    print(f"Listes Top-{top_k_retrieval} générées -> Train: {len(train_rr_samples)} | Val: {len(val_rr_samples)} | Test: {len(test_rr_samples)}")

    catalog_embeds_gpu = catalog_embeds_cpu.to(device)
    rr_collate_fn = partial(collate_topk_batch, catalog_embeds_gpu=catalog_embeds_gpu)

    rr_train_loader = DataLoader(
        TopKListDataset(train_rr_samples), batch_size=256, shuffle=True, collate_fn=rr_collate_fn
    )
    rr_val_loader = DataLoader(
        TopKListDataset(val_rr_samples), batch_size=256, shuffle=False, collate_fn=rr_collate_fn
    )
    rr_test_loader = DataLoader(
        TopKListDataset(test_rr_samples), batch_size=256, shuffle=False, collate_fn=rr_collate_fn
    )

    reranker = SetRankReranker(embed_dim=output_dim, num_heads=4, num_layers=2, dropout=0.15).to(device)
    rr_optimizer = torch.optim.AdamW(reranker.parameters(), lr=1e-3, weight_decay=1e-3)
    rr_scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(rr_optimizer, T_max=rerank_epochs, eta_min=1e-5)

    best_rr_ndcg10 = 0.0
    for ep in range(1, rerank_epochs + 1):
        reranker.train()
        rr_loss_sum = 0.0
        for (
            cand_embeds,
            retrieval_scores,
            cand_log_pop,
            seed_embeds,
            seed_ratings,
            seed_mask,
            labels,
            _,
        ) in rr_train_loader:
            rr_optimizer.zero_grad(set_to_none=True)
            logits = reranker(
                cand_embeds, retrieval_scores, cand_log_pop, seed_embeds, seed_ratings, seed_mask
            )
            loss = listwise_attention_rank_loss(logits, labels)
            loss.backward()
            rr_optimizer.step()
            rr_loss_sum += loss.item()

        rr_scheduler.step()
        val_rr = evaluate_reranker(reranker, rr_val_loader, k=10)
        print(
            f"Rerank Epoch {ep:02d}/{rerank_epochs:02d} | Loss: {rr_loss_sum/len(rr_train_loader):.4f} | "
            f"Val NDCG@10: {val_rr['tt_ndcg10']:.2f} -> {val_rr['sr_ndcg10']:.2f} | "
            f"HR@10: {val_rr['sr_hr10']*100:.2f}%"
        )

        if val_rr["sr_ndcg10"] > best_rr_ndcg10:
            best_rr_ndcg10 = val_rr["sr_ndcg10"]
            torch.save(reranker.state_dict(), "best_setrank_reranker.pt")

    # 4. Évaluation finale sur le test (Two-Tower seul vs Two-Tower + SetRank Top-100)
    reranker.load_state_dict(torch.load("best_setrank_reranker.pt", map_location=device, weights_only=True))
    final_test = evaluate_reranker(reranker, rr_test_loader, k=10)

    print("\n" + "=" * 72)
    print("ÉVALUATION FINALE TEST (TOP-10)")
    print(
        f"  1. Two-Tower seul          -> HR@10: {final_test['tt_hr10']*100:.2f}% | "
        f"Recall@10: {final_test['tt_recall10']*100:.2f}% | NDCG@10: {final_test['tt_ndcg10']:.2f}"
    )
    print(
        f"  2. Two-Tower + SetRank 100 -> HR@10: {final_test['sr_hr10']*100:.2f}% | "
        f"Recall@10: {final_test['sr_recall10']*100:.2f}% | NDCG@10: {final_test['sr_ndcg10']:.2f}"
    )
    print("=" * 72)

    # Sauvegarde du bundle complet (Two-Tower + SetRank)
    torch.save(
        {
            "model_state_dict": model.state_dict(),
            "reranker_state_dict": reranker.state_dict(),
            "top_k_retrieval": top_k_retrieval,
            "num_items": num_items,
            "feat_dim": feat_dim,
            "embed_dim": embed_dim,
            "output_dim": output_dim,
            "item_features_tensor": item_features_tensor.cpu(),
            "movies_catalog": movies_catalog,
            "epoch": epoch_idx,
            "loss": losses,
            "hr": hit_rate,
            "recall": recall,
            "ndcg": ndcg,
            "arp": arp,
            "test_metrics": final_test,
            "item_counts": item_counts.cpu(),
        },
        "two_tower_setrank_bundle.pt",
    )
    print("Bundle complet sauvegardé sous 'two_tower_setrank_bundle.pt'")
    return model, reranker, final_test


def resume_reranker_pipeline(
    checkpoint_path="best_two_tower_model_2.pt",
    data_dir="./netflix dataset",
    use_full_dataset=True,
    rerank_epochs=15,
    batch_size=1024,
    embed_dim=128,
    output_dim=128,
    max_seeds=20,
    top_k_retrieval=100,
):
    use_cuda = torch.cuda.is_available()
    device = torch.device("cuda" if use_cuda else "cpu")
    device_name = torch.cuda.get_device_name(0) if use_cuda else "CPU"
    print(f"Reprise Stage 2 sur {device_name} depuis '{checkpoint_path}'...")

    (
        base_train_df,
        rerank_train_df,
        val_df,
        test_df,
        item_features_tensor,
        item_counts,
        num_items,
        movies_catalog,
    ) = load_and_preprocess_data(data_dir, use_full_dataset=use_full_dataset)
    item_features_tensor = item_features_tensor.to(device)
    feat_dim = item_features_tensor.shape[1]

    # Chargement des poids Two-Tower pré-entraînés
    model = TwoTowerRecommender(
        num_items=num_items,
        feat_dim=feat_dim,
        embed_dim=embed_dim,
        output_dim=output_dim,
        dropout=0.15,
    ).to(device)
    model.load_state_dict(torch.load(checkpoint_path, map_location=device, weights_only=True))
    model.eval()

    eval_collate_fn = partial(collate_eval_two_tower, item_features_tensor=item_features_tensor)

    rerank_source_loader = DataLoader(
        EvalTwoTowerDataset(base_train_df, rerank_train_df, max_seeds=max_seeds),
        batch_size=batch_size, shuffle=False, collate_fn=eval_collate_fn, num_workers=0,
    )
    val_history_df = pd.concat([base_train_df, rerank_train_df], ignore_index=True)
    val_loader = DataLoader(
        EvalTwoTowerDataset(val_history_df, val_df, max_seeds=max_seeds),
        batch_size=batch_size, shuffle=False, collate_fn=eval_collate_fn, num_workers=0,
    )
    full_history_df = pd.concat([val_history_df, val_df], ignore_index=True)
    test_loader = DataLoader(
        EvalTwoTowerDataset(full_history_df, test_df, max_seeds=max_seeds),
        batch_size=batch_size, shuffle=False, collate_fn=eval_collate_fn, num_workers=0,
    )

    # Libère les DataFrames bruts de la RAM avant d'extraire les listes Top-100
    del base_train_df, rerank_train_df, val_df, test_df, val_history_df, full_history_df
    gc.collect()

    print(f"\n=== EXTRACTION TOP-{top_k_retrieval} (VERSION ALLÉGÉE) ===")
    train_rr_samples, catalog_embeds_cpu = build_top_k_rerank_dataset(
        model, rerank_source_loader, item_features_tensor, item_counts, num_items,
        device, top_k_retrieval=top_k_retrieval, keep_empty_lists=False,
    )
    del rerank_source_loader
    gc.collect()

    val_rr_samples, _ = build_top_k_rerank_dataset(
        model, val_loader, item_features_tensor, item_counts, num_items,
        device, top_k_retrieval=top_k_retrieval, keep_empty_lists=True,
    )
    del val_loader
    gc.collect()

    test_rr_samples, _ = build_top_k_rerank_dataset(
        model, test_loader, item_features_tensor, item_counts, num_items,
        device, top_k_retrieval=top_k_retrieval, keep_empty_lists=True,
    )
    del test_loader
    gc.collect()

    print(f"Listes générées -> Train: {len(train_rr_samples)} | Val: {len(val_rr_samples)} | Test: {len(test_rr_samples)}")

    catalog_embeds_gpu = catalog_embeds_cpu.to(device)
    rr_collate_fn = partial(collate_topk_batch, catalog_embeds_gpu=catalog_embeds_gpu)

    rr_train_loader = DataLoader(TopKListDataset(train_rr_samples), batch_size=256, shuffle=True, collate_fn=rr_collate_fn)
    rr_val_loader = DataLoader(TopKListDataset(val_rr_samples), batch_size=256, shuffle=False, collate_fn=rr_collate_fn)
    rr_test_loader = DataLoader(TopKListDataset(test_rr_samples), batch_size=256, shuffle=False, collate_fn=rr_collate_fn)

    reranker = SetRankReranker(embed_dim=output_dim, num_heads=4, num_layers=2, dropout=0.15).to(device)
    rr_optimizer = torch.optim.AdamW(reranker.parameters(), lr=1e-3, weight_decay=1e-3)
    rr_scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(rr_optimizer, T_max=rerank_epochs, eta_min=1e-5)

    best_rr_ndcg10 = 0.0
    for ep in range(1, rerank_epochs + 1):
        reranker.train()
        rr_loss_sum = 0.0
        for cand_embeds, retrieval_scores, cand_log_pop, seed_embeds, seed_ratings, seed_mask, labels, _ in rr_train_loader:
            rr_optimizer.zero_grad(set_to_none=True)
            logits = reranker(cand_embeds, retrieval_scores, cand_log_pop, seed_embeds, seed_ratings, seed_mask)
            loss = listwise_attention_rank_loss(logits, labels)
            loss.backward()
            rr_optimizer.step()
            rr_loss_sum += loss.item()

        rr_scheduler.step()
        val_rr = evaluate_reranker(reranker, rr_val_loader, k=10)
        print(
            f"Rerank Epoch {ep:02d}/{rerank_epochs:02d} | Loss: {rr_loss_sum/len(rr_train_loader):.4f} | "
            f"Val NDCG@10: {val_rr['tt_ndcg10']:.2f} -> {val_rr['sr_ndcg10']:.2f} | "
            f"HR@10: {val_rr['sr_hr10']*100:.2f}%"
        )

        if val_rr["sr_ndcg10"] > best_rr_ndcg10:
            best_rr_ndcg10 = val_rr["sr_ndcg10"]
            torch.save(reranker.state_dict(), "best_setrank_reranker.pt")

    reranker.load_state_dict(torch.load("best_setrank_reranker.pt", map_location=device, weights_only=True))
    final_test = evaluate_reranker(reranker, rr_test_loader, k=10)

    print("\n" + "=" * 72)
    print("ÉVALUATION FINALE TEST (TOP-10)")
    print(f"  1. Two-Tower seul          -> HR@10: {final_test['tt_hr10']*100:.2f}% | Recall@10: {final_test['tt_recall10']*100:.2f}% | NDCG@10: {final_test['tt_ndcg10']:.2f}")
    print(f"  2. Two-Tower + SetRank 100 -> HR@10: {final_test['sr_hr10']*100:.2f}% | Recall@10: {final_test['sr_recall10']*100:.2f}% | NDCG@10: {final_test['sr_ndcg10']:.2f}")
    print("=" * 72)

    torch.save(
        {
            "model_state_dict": model.state_dict(),
            "reranker_state_dict": reranker.state_dict(),
            "top_k_retrieval": top_k_retrieval,
            "num_items": num_items,
            "feat_dim": feat_dim,
            "embed_dim": embed_dim,
            "output_dim": output_dim,
            "item_features_tensor": item_features_tensor.cpu(),
            "movies_catalog": movies_catalog,
            "test_metrics": final_test,
            "item_counts": item_counts.cpu(),
        },
        "two_tower_setrank_bundle.pt",
    )
    print("Bundle complet sauvegardé sous 'two_tower_setrank_bundle.pt'")


if __name__ == "__main__":
    train_pipeline(
        data_dir="./netflix dataset",
        use_full_dataset=True,
        epochs=12,
        rerank_epochs=15,
        batch_size=1024,
        lr=5e-4,
        embed_dim=128,
        output_dim=128,
        max_seeds=20,
        num_hard_negs=256,
        top_k_retrieval=100,
    )