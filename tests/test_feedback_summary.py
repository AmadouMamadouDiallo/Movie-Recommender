"""Tests du résumé de feedback unifié (voix et texte) via /api/confirm et /api/agent/text.

Les appels LLM (Whisper, Ollama) sont mockés pour ne pas dépendre d'infrastructure externe.
"""

import json
import logging
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

FILMLANE_DIR = Path(__file__).resolve().parent.parent / "FILMLANE"
sys.path.insert(0, str(FILMLANE_DIR))

from backend.main import app  # noqa: E402
from backend.tools.tools import VoiceOpinionResult, RatingResult, search_movie  # noqa: E402
from backend.database.database import (  # noqa: E402
    init_db,
    get_user_feedback,
)
from backend.services import recommender_service  # noqa: E402
from backend.api import voice as voice_module  # noqa: E402
from backend.tools import tools as tools_module  # noqa: E402

logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")


@pytest.fixture
def summary_client(tmp_path, monkeypatch):
    """Configure le client avec base SQLite temporaire et tous les LLM mockés."""
    tmp_db = tmp_path / "test_summary.db"
    monkeypatch.setattr("backend.database.database.DB_PATH", tmp_db)
    init_db()

    monkeypatch.setattr(
        voice_module,
        "transcribe_pcm16",
        lambda pcm, final=False: "j'ai adoré Inception",
    )

    fake_opinion = VoiceOpinionResult(
        movie_title="Inception",
        title_mention="Inception",
        opinion="j'ai adoré",
        confidence=0.9,
    )
    monkeypatch.setattr(
        voice_module,
        "extract_voice_opinion",
        lambda transcription: fake_opinion,
    )

    fake_rating = RatingResult(
        rating=5,
        sentiment="positive",
        confidence=0.9,
        reason="test",
    )
    monkeypatch.setattr(
        tools_module,
        "opinion_to_rating",
        lambda opinion: fake_rating,
    )

    return TestClient(app)


def test_confirm_returns_summary(voice_client_if_needed=None):
    """Placeholder : le vrai test est test_confirm_returns_summary_with_mock."""
    pass


def test_confirm_returns_summary_with_mock(summary_client):
    """POST /api/confirm doit retourner result.summary avec les bons champs."""
    client = summary_client

    # Trouve l'ID TMDB d'Inception dans le catalogue réel
    inception_results = search_movie("Inception")
    assert len(inception_results) > 0, "Inception doit être trouvé dans movies.csv"
    inception_tmdb_id = inception_results[0]["tmdb_id"]

    response = client.post(
        "/api/confirm",
        json={
            "movie_title": "Inception",
            "opinion": "j'ai adoré",
            "selected_tmdb_id": inception_tmdb_id,
        },
    )
    assert response.status_code == 200, f"Status {response.status_code}: {response.text}"
    result = response.json()

    assert result.get("status") == "success", f"Statut inattendu: {result}"
    assert "summary" in result, f"summary absent: {result}"

    summary = result["summary"]
    assert summary["movie"] == "Inception"
    assert summary["score"] == 5
    assert summary["sentiment"] == "positive"
    assert summary["opinion"] == "j'ai adoré"
    assert summary["note_ignoree"] is False  # 5 >= 3.5


def test_agent_text_returns_summary_and_recommendations(summary_client):
    """POST /api/agent/text doit retourner result.summary ET result.recommendations (flux texte complet)."""
    client = summary_client

    inception_results = search_movie("Inception")
    assert len(inception_results) > 0
    inception_tmdb_id = inception_results[0]["tmdb_id"]

    response = client.post(
        "/api/agent/text",
        json={
            "movie_title": "Inception",
            "opinion": "j'ai adoré",
            "selected_tmdb_id": inception_tmdb_id,
        },
    )
    assert response.status_code == 200, f"Status {response.status_code}: {response.text}"
    result = response.json()

    assert result.get("status") == "success", f"Statut inattendu: {result}"
    assert "summary" in result, f"summary absent: {result}"

    summary = result["summary"]
    assert summary["movie"] == "Inception"
    assert summary["score"] == 5
    assert summary["sentiment"] == "positive"
    assert summary["opinion"] == "j'ai adoré"
    assert summary["note_ignoree"] is False  # 5 >= 3.5

    # Les recommandations doivent être présentes et non vides
    recs = result.get("recommendations")
    assert recs is not None and len(recs) > 0, f"Recommandations vides ou absentes: {recs}"

    # Aucun seed (film déjà noté) dans les recommandations
    rec_tmdb_ids = [r["tmdb_id"] for r in recs]
    assert inception_tmdb_id not in rec_tmdb_ids, (
        f"Le seed {inception_tmdb_id} ne doit pas apparaître dans les recommandations"
    )

    # Aucune erreur silencieuse
    assert "recommendations_error" not in result, (
        f"Erreur silencieuse détectée: {result.get('recommendations_error')}"
    )


def test_agent_text_low_rating_ignored(summary_client):
    """POST /api/agent/text avec un avis négatif (rating < 3.5) -> note_ignoree=True, pas de recommandations."""
    client = summary_client

    inception_results = search_movie("Inception")
    assert len(inception_results) > 0
    inception_tmdb_id = inception_results[0]["tmdb_id"]

    # Monkeypatch opinion_to_rating pour retourner une note 2 (< 3.5)
    from backend.agent.schemas import RatingResult

    low_rating = RatingResult(
        rating=2,
        sentiment="negative",
        confidence=0.9,
        reason="test low rating",
    )
    import backend.tools.tools as tools_module

    original_opinion_to_rating = tools_module.opinion_to_rating
    tools_module.opinion_to_rating = lambda opinion: low_rating

    try:
        response = client.post(
            "/api/agent/text",
            json={
                "movie_title": "Inception",
                "opinion": "je n'ai pas aimé",
                "selected_tmdb_id": inception_tmdb_id,
            },
        )
        assert response.status_code == 200, f"Status {response.status_code}: {response.text}"
        result = response.json()

        assert result.get("status") == "success", f"Statut inattendu: {result}"
        summary = result.get("summary", {})
        assert summary.get("note_ignoree") is True, (
            f"note_ignoree doit être True pour rating < 3.5, obtenu: {summary}"
        )
    finally:
        tools_module.opinion_to_rating = original_opinion_to_rating


def test_summary_none_rating_when_rating_none(monkeypatch, tmp_path):
    """build_summary doit renvoyer score None et note_ignoree True quand rating est None."""
    from backend.services.feedback_summary import build_summary
    from backend.agent.schemas import RatingResult, MovieFeedbackResult

    # rating None
    fb = MovieFeedbackResult(
        tmdb_id=123,
        movie_title="Test Film",
        release_year=2020,
        opinion="bizarre",
        evaluation=RatingResult(rating=None, sentiment="unclear", confidence=0.0, reason="test"),
    )
    summary = build_summary(fb)
    assert summary["score"] is None
    assert summary["note_ignoree"] is True

    # rating 3 (< 3.5)
    fb2 = MovieFeedbackResult(
        tmdb_id=124,
        movie_title="Test Film 2",
        release_year=2021,
        opinion="moyen",
        evaluation=RatingResult(rating=3, sentiment="mixed", confidence=0.5, reason="test"),
    )
    summary2 = build_summary(fb2)
    assert summary2["score"] == 3
    assert summary2["note_ignoree"] is True
