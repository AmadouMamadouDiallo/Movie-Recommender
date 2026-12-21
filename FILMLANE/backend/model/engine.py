import torch

from backend.config import BUNDLE_PATH, MIN_SEED_RATING
from backend.model.architecture import (
    AttentionSeedTower,
    CandidateTower,
    TwoTowerRecommender,
    SetRankReranker,
)


class RecommenderEngine:
    """Moteur d'inférence Two-Tower + SetRank (singleton, chargement paresseux)."""

    _instance = None

    def __new__(cls, bundle_path: str | None = None):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self, bundle_path: str | None = None):
        if self._initialized:
            return
        self._initialized = True

        self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        bundle_path = bundle_path or str(BUNDLE_PATH)
        print(f"Chargement du bundle d'inférence sur {self.device}...")
        bundle = torch.load(bundle_path, map_location=self.device, weights_only=False)

        self.catalog = bundle["movies_catalog"]
        self.num_items = bundle["num_items"]
        self.feat_dim = bundle["feat_dim"]

        self.model = TwoTowerRecommender(
            num_items=self.num_items,
            feat_dim=bundle["feat_dim"],
            embed_dim=bundle["embed_dim"],
            output_dim=bundle["output_dim"],
        ).to(self.device)
        self.model.seed_tower.load_state_dict(bundle["seed_tower_state_dict"])
        self.model.eval()

        # SetRankReranker optionnel
        if "reranker_state_dict" in bundle:
            self.reranker = SetRankReranker(embed_dim=bundle["output_dim"]).to(self.device)
            self.reranker.load_state_dict(bundle["reranker_state_dict"])
            self.reranker.eval()
        else:
            self.reranker = None

        # Index tmdb <-> item_idx
        self.tmdb_to_idx = dict(zip(self.catalog["tmdbId"], self.catalog["item_idx"]))
        self.idx_to_tmdb = {int(v): int(k) for k, v in self.tmdb_to_idx.items()}

        # Popularité (formule training L605-606)
        item_counts = bundle.get("item_counts")
        if item_counts is not None:
            if isinstance(item_counts, torch.Tensor):
                item_counts = item_counts.to(self.device).float()
            else:
                item_counts = torch.tensor(item_counts, device=self.device, dtype=torch.float32)
            self.log_pop = torch.log1p(item_counts) / torch.log1p(item_counts).max().clamp(min=1e-6)
        else:
            self.log_pop = torch.zeros(self.num_items, device=self.device)

        self.catalog_embeds = bundle["catalog_embeds"].to(self.device).float()

        print(f"Catalogue prêt : {self.num_items - 1} films indexés.\n")

    # ------------------------------------------------------------------
    # API publique
    # ------------------------------------------------------------------
    def has(self, tmdb_id: int) -> bool:
        """Vérifie si un tmdb_id est présent dans le catalogue du modèle."""
        return int(tmdb_id) in self.tmdb_to_idx

    def popular(self, n: int = 10):
        """Retourne les n films les plus populaires (tri par item_counts)."""
        n = max(1, min(n, self.num_items - 1))
        top_scores, top_positions = torch.topk(self.log_pop, k=n)
        results = []
        for pos, score in zip(top_positions.tolist(), top_scores.tolist()):
            item_idx = pos + 1
            row = self.catalog[self.catalog["item_idx"] == item_idx].iloc[0]
            results.append({
                "tmdb_id": int(row["tmdbId"]),
                "title": row["title"],
                "score": float(score),
            })
        return results

    def recommend(
        self,
        seeds: list[dict],
        top_k: int = 10,
        rerank: bool = True,
        exclude_tmdb_ids: tuple = (),
    ) -> dict:
        """
        Recommande des films à partir de seeds {tmdb_id, rating}.

        Returns:
            {"recommendations": [{tmdb_id, title, score}, ...], "ignored": [...]}
        """
        top_k = max(1, min(50, top_k))

        seed_ids_list, seed_ratings_list, ignored = [], [], []
        exclude_set = set(int(t) for t in exclude_tmdb_ids)

        for seed in seeds:
            tmdb_id = int(seed["tmdb_id"])
            rating = float(seed["rating"])

            if tmdb_id not in self.tmdb_to_idx:
                ignored.append({"tmdb_id": tmdb_id, "rating": rating, "reason": "not_in_model"})
                continue

            if rating < MIN_SEED_RATING:
                ignored.append({"tmdb_id": tmdb_id, "rating": rating, "reason": "rating<3.5"})
                continue

            idx = self.tmdb_to_idx[tmdb_id]
            seed_ids_list.append(idx)
            seed_ratings_list.append((rating - 3.0) / 2.0)

        if not seed_ids_list:
            raise ValueError("no_valid_seed")

        seed_ids = torch.tensor([seed_ids_list], dtype=torch.long, device=self.device)
        seed_feats = torch.zeros(len(seed_ids_list), self.feat_dim, device=self.device)
        seed_ratings = torch.tensor([seed_ratings_list], dtype=torch.float32, device=self.device)
        padding_mask = torch.zeros_like(seed_ids, dtype=torch.bool, device=self.device)

        with torch.no_grad():
            z_seed = self.model.seed_tower(seed_ids, seed_feats, seed_ratings, padding_mask)
            scores = torch.matmul(z_seed, self.catalog_embeds.T).squeeze(0)

            # Exclure seeds + exclude_tmdb_ids (scores est 0-indexé, item_idx commence à 1)
            exclude_idx_list = list(seed_ids_list)
            for tmdb_id in exclude_set:
                if tmdb_id in self.tmdb_to_idx:
                    exclude_idx_list.append(self.tmdb_to_idx[tmdb_id])
            for idx in exclude_idx_list:
                scores[idx - 1] = -1e9

            if rerank and self.reranker is not None:
                # Top-100 par retrieval
                k_retrieve = min(100, self.num_items - 1)
                top_scores, top_indices = torch.topk(scores, k=k_retrieve)
                cand_ids = top_indices + 1  # item_idx

                cand_embeds = self.catalog_embeds[cand_ids - 1]
                cand_log_pop = self.log_pop[cand_ids - 1]

                # seed_item_embeds = candidate tower embeddings (PAS la tour seed)
                seed_item_embeds = self.catalog_embeds[seed_ids[0] - 1].unsqueeze(0)  # [1, L, D]

                rerank_scores = self.reranker(
                    cand_embeds=cand_embeds.unsqueeze(0),
                    retrieval_scores=top_scores.unsqueeze(0),
                    cand_log_pop=cand_log_pop.unsqueeze(0),
                    seed_item_embeds=seed_item_embeds,
                    seed_ratings=seed_ratings,
                    seed_padding_mask=padding_mask,
                ).squeeze(0)

                final_scores, final_positions = torch.topk(rerank_scores, k=top_k)
                final_cand_ids = cand_ids[final_positions]
            else:
                final_scores, final_positions = torch.topk(scores, k=top_k)
                final_cand_ids = final_positions + 1

        recommendations = []
        for idx, score in zip(final_cand_ids.tolist(), final_scores.tolist()):
            row = self.catalog[self.catalog["item_idx"] == idx].iloc[0]
            recommendations.append({
                "tmdb_id": int(row["tmdbId"]),
                "title": row["title"],
                "score": float(score),
            })

        return {"recommendations": recommendations, "ignored": ignored}


# ------------------------------------------------------------------
# Singleton
# ------------------------------------------------------------------
_engine_singleton = None


def get_engine(bundle_path: str | None = None) -> RecommenderEngine:
    global _engine_singleton
    if _engine_singleton is None:
        _engine_singleton = RecommenderEngine(bundle_path)
    return _engine_singleton


# ------------------------------------------------------------------
# Point d'entrée CLI
# ------------------------------------------------------------------
if __name__ == "__main__":
    engine = get_engine()
    seeds = [{"tmdb_id": 27205, "rating": 5.0}, {"tmdb_id": 603, "rating": 4.5}]
    try:
        result = engine.recommend(seeds, top_k=10, rerank=True)
        print(f"\nTop-10 Recommandations :")
        for rank, rec in enumerate(result["recommendations"], 1):
            print(f"  {rank:02d}. tmdb_id={rec['tmdb_id']} | {rec['title']:<60} | Score : {rec['score']:.2f}")
        if result["ignored"]:
            print(f"\nIgnorés :")
            for ig in result["ignored"]:
                print(f"  tmdb_id={ig['tmdb_id']} | rating={ig['rating']} | reason={ig['reason']}")
    except ValueError as e:
        print(f"Erreur : {e}")
