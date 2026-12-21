"""Test de la chaîne vocale complète : agent puis modèle, sans Whisper ni Ollama réels."""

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

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")


@pytest.fixture
def voice_client(tmp_path, monkeypatch):
    tmp_db = tmp_path / "test_voice_chain.db"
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

    call_count = {"recommend": 0}
    original_get_engine = recommender_service.get_engine

    def counting_get_engine():
        engine = original_get_engine()
        original_recommend = engine.recommend

        def counting_recommend(*args, **kwargs):
            call_count["recommend"] += 1
            return original_recommend(*args, **kwargs)

        engine.recommend = counting_recommend
        return engine

    monkeypatch.setattr(recommender_service, "get_engine", counting_get_engine)

    return TestClient(app), call_count


def test_voice_chain_agent_then_model(voice_client):
    test_client, call_count = voice_client

    # --- Étape 1 : trouver l'ID TMDB d'Inception dans le catalogue réel ---
    inception_results = search_movie("Inception")
    assert len(inception_results) > 0, "Inception doit être trouvé dans movies.csv"
    inception_tmdb_id = inception_results[0]["tmdb_id"]

    # --- Étape 2 : WebSocket /ws/transcribe ---
    with test_client.websocket_connect("/ws/transcribe") as websocket:
        websocket.send_bytes(b"\x00" * 32000)
        websocket.send_text(json.dumps({"type": "stop"}))

        transcript_received = False
        voice_result_received = False
        candidates = []

        for _ in range(10):
            message = websocket.receive_json()
            msg_type = message.get("type")

            if msg_type == "transcript":
                transcript_received = True
                assert message.get("text") == "j'ai adoré Inception"

            elif msg_type == "voice_result":
                voice_result_received = True
                result = message.get("result", {})
                assert result.get("status") == "selection_required", (
                    f"Statut attendu selection_required, obtenu {result.get('status')}"
                )
                candidates = result.get("candidates", [])
                assert len(candidates) > 0, "Des candidats doivent être retournés"
                tmdb_ids = [c["tmdb_id"] for c in candidates]
                assert inception_tmdb_id in tmdb_ids, (
                    f"Inception ({inception_tmdb_id}) absent des candidates {tmdb_ids}"
                )
                break

        assert transcript_received, "Aucun message 'transcript' reçu"
        assert voice_result_received, "Aucun message 'voice_result' reçu"

    # --- Étape 3 : POST /api/confirm ---
    response = test_client.post(
        "/api/confirm",
        json={
            "movie_title": "Inception",
            "opinion": "j'ai adoré",
            "selected_tmdb_id": inception_tmdb_id,
        },
    )

    assert response.status_code == 200, (
        f"Status HTTP inattendu {response.status_code}: {response.text}"
    )
    result = response.json()

    # --- Assertions ---
    assert result.get("status") == "success", (
        f"Statut attendu 'success', obtenu {result.get('status')}: {result}"
    )

    feedback = result.get("feedback")
    assert feedback is not None, "Le champ 'feedback' est absent"
    assert feedback.get("evaluation", {}).get("rating") == 5, (
        f"Note attendue 5, obtenue {feedback.get('evaluation', {}).get('rating')}"
    )

    feedbacks = get_user_feedback("default")
    assert len(feedbacks) >= 1, "Aucun feedback enregistré dans user_movie_feedback"
    assert any(fb["tmdb_id"] == inception_tmdb_id for fb in feedbacks), (
        f"Le film {inception_tmdb_id} n'est pas dans la base de feedbacks"
    )

    assert call_count["recommend"] >= 1, (
        f"engine.recommend n'a pas été appelé (count={call_count['recommend']})"
    )

    recs = result.get("recommendations")
    assert recs is not None and len(recs) > 0, (
        f"Recommandations vides ou absentes: {recs}"
    )

    rec_tmdb_ids = [r["tmdb_id"] for r in recs]
    assert inception_tmdb_id not in rec_tmdb_ids, (
        f"Le seed {inception_tmdb_id} ne doit pas apparaître dans les recommandations"
    )

    assert "recommendations_error" not in result, (
        f"Erreur silencieuse détectée: {result.get('recommendations_error')}"
    )