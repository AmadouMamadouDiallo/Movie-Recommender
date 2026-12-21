"""Tests end-to-end pour l'API FilmLane.

Exécution (depuis FILMLANE/) :
    cd FILMLANE
    pytest ../tests/test_e2e.py

Prérequis :
    - L'API doit être démarrée : uvicorn backend.main:app --reload
    - Pour le test agent (test_4), Ollama doit être accessible
      (export RUN_AGENT_TESTS=1 pour l'activer).
"""

import os

import pytest
from fastapi.testclient import TestClient

from backend.main import app

client = TestClient(app)

# IDs TMDB vérifiés dans le catalogue FILMLANE/backend/data/movies.csv
TMDB_INCEPTION = 27205  # Inception
TMDB_MATRIX = 603       # The Matrix
TMDB_TOY_STORY = 862    # Toy Story (pour le test de seed ignoré)

RUN_AGENT_TESTS = os.getenv("RUN_AGENT_TESTS", "0") == "1"


class TestMoviesSearch:
    def test_search_inception_returns_tmdb_id(self):
        """GET /api/movies/search?q=inception -> 200, tmdb_id présent."""
        response = client.get("/api/movies/search", params={"q": "inception"})
        assert response.status_code == 200
        data = response.json()
        assert isinstance(data, list) and len(data) > 0
        assert "tmdb_id" in data[0]
        # Inception (27205) doit figurer dans les résultats
        tmdb_ids = [item["tmdb_id"] for item in data]
        assert TMDB_INCEPTION in tmdb_ids


class TestRecommend:
    def test_recommend_two_seeds_returns_10_no_seeds(self):
        """POST /api/recommend seeds 27205:5 + 603:4.5, top_k 10 -> 10 résultats, aucun seed dedans."""
        seeds = [
            {"tmdb_id": TMDB_INCEPTION, "rating": 5.0},
            {"tmdb_id": TMDB_MATRIX, "rating": 4.5},
        ]
        response = client.post(
            "/api/recommend",
            json={"seeds": seeds, "top_k": 10, "rerank": True},
        )
        assert response.status_code == 200
        data = response.json()
        recommendations = data.get("recommendations", [])
        assert len(recommendations) == 10, f"Attendu 10 recommandations, obtenu {len(recommendations)}"

        recommended_ids = {r["tmdb_id"] for r in recommendations}
        seed_ids = {s["tmdb_id"] for s in seeds}
        assert recommended_ids.isdisjoint(seed_ids), (
            "Les seeds ne doivent pas apparaître dans les recommandations"
        )

    def test_recommend_single_seed_rating_3_ignored(self):
        """POST /api/recommend avec un seul seed à rating 3 -> ignored non vide (ou erreur no_valid_seed)."""
        seeds = [{"tmdb_id": TMDB_TOY_STORY, "rating": 3.0}]
        response = client.post(
            "/api/recommend",
            json={"seeds": seeds, "top_k": 10, "rerank": True},
        )
        # Cas 1 : l'API retourne 200 avec une liste 'ignored' non vide
        if response.status_code == 200:
            data = response.json()
            ignored = data.get("ignored", [])
            assert len(ignored) > 0, "La liste 'ignored' doit être non vide pour un seed rating < 3,5"
        # Cas 2 : l'API retourne une erreur (le moteur lève ValueError("no_valid_seed"))
        else:
            assert response.status_code in (422, 500), (
                f"Statut inattendu {response.status_code}"
            )
            body = response.json() if response.headers.get("content-type", "").startswith("application/json") else {}
            detail = str(body.get("detail", ""))
            assert "no_valid_seed" in detail or "ignored" in detail, (
                f"Le corps doit mentionner no_valid_seed ou ignored, obtenu : {detail}"
            )


class TestAgentText:
    @pytest.mark.skipif(not RUN_AGENT_TESTS, reason="Test agent nécessite Ollama (RUN_AGENT_TESTS=1)")
    def test_agent_text_returns_success_and_recommendations(self):
        """POST /api/agent/text -> success + recommendations."""
        payload = {
            "movie_title": "Inception",
            "opinion": "j'ai adoré",
            "selected_tmdb_id": TMDB_INCEPTION,
        }
        response = client.post("/api/agent/text", json=payload)
        assert response.status_code == 200
        data = response.json()
        assert data.get("status") == "success"
        assert "recommendations" in data
        assert len(data["recommendations"]) > 0
