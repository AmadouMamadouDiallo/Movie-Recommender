import asyncio
import json
import logging
import os

import numpy as np
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from faster_whisper import WhisperModel

from backend.tools.tools import (
    extract_voice_opinion,
    search_movie,
    capture_movie_feedback,
)
from backend.database.database import init_db, save_feedback
from backend.services.recommender_service import recommend_for_user, with_poster
from backend.services.feedback_summary import build_summary
from contextlib import asynccontextmanager

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16_000
TRANSCRIBE_EVERY_SECONDS = 3.0
MAX_RECORDING_SECONDS = 120

WHISPER_MODEL_SIZE = os.getenv("WHISPER_MODEL", "small")
WHISPER_DEVICE = os.getenv("WHISPER_DEVICE", "cpu")
WHISPER_COMPUTE_TYPE = os.getenv("WHISPER_COMPUTE_TYPE", "int8")

router = APIRouter()

_model = None

class ConfirmMovieRequest(BaseModel):
    movie_title: str = Field(min_length=1)
    opinion: str = Field(min_length=1)
    selected_tmdb_id: int


def get_model() -> WhisperModel:
    global _model
    if _model is None:
        _model = WhisperModel(
            WHISPER_MODEL_SIZE,
            device=WHISPER_DEVICE,
            compute_type=WHISPER_COMPUTE_TYPE,
        )
    return _model


def transcribe_pcm16(pcm_bytes: bytes, final: bool = False) -> str:
    if not pcm_bytes:
        return ""

    audio_int16 = np.frombuffer(pcm_bytes, dtype="<i2")
    if audio_int16.size == 0:
        return ""

    audio = audio_int16.astype(np.float32) / 32768.0
    segments, _info = get_model().transcribe(
        audio,
        language="fr",
        beam_size=3 if final else 1,
        vad_filter=True,
        condition_on_previous_text=False,
    )
    return " ".join(segment.text.strip() for segment in segments).strip()


def analyze_transcription(transcription: str) -> dict:
    logger.info("analyze_transcription debut: transcription=%r", transcription[:80])
    if not transcription.strip():
        logger.info("analyze_transcription fin: clarification_required (transcription vide)")
        return {
            "status": "clarification_required",
            "message": "Aucune parole n'a été détectée.",
            "transcription": transcription,
        }

    extraction = extract_voice_opinion(transcription)

    result = {
        "transcription": transcription,
        "title_mention": extraction.title_mention,
        "movie_title": extraction.movie_title,
        "opinion": extraction.opinion,
        "confidence": extraction.confidence,
    }

    if not extraction.opinion:
        logger.info("analyze_transcription fin: clarification_required (pas d'opinion)")
        return {
            "status": "clarification_required",
            **result,
            "message": extraction.clarification_reason or "L'avis n'a pas été identifié.",
        }

    search_query = extraction.movie_title or extraction.title_mention
    if not search_query:
        logger.info("analyze_transcription fin: clarification_required (pas de titre)")
        return {
            "status": "clarification_required",
            **result,
            "message": extraction.clarification_reason or "Le titre du film n'a pas été identifié.",
        }

    candidates = search_movie(search_query)
    if not candidates and extraction.title_mention and extraction.title_mention != search_query:
        candidates = search_movie(extraction.title_mention)

    if not candidates:
        logger.info("analyze_transcription fin: movie_not_found pour %r", search_query)
        return {
            "status": "movie_not_found",
            **result,
            "search_query": search_query,
            "message": "Aucun film correspondant trouvé dans le catalogue.",
        }

    logger.info("analyze_transcription fin: selection_required (%d candidats)", len(candidates))
    return {
        "status": "selection_required",
        **result,
        "search_query": search_query,
        "candidates": candidates,
    }


@router.post("/api/confirm")
async def confirm_movie(payload: ConfirmMovieRequest):
    result = await asyncio.to_thread(
        capture_movie_feedback,
        payload.movie_title,
        payload.opinion,
        payload.selected_tmdb_id,
    )

    if result.get("status") == "success":
        feedback = result.get("feedback")

        if feedback is not None:
            save_result = await asyncio.to_thread(
                save_feedback,
                feedback,
                "default",
            )

            result["persistence"] = save_result

            if hasattr(feedback, "model_dump"):
                result["feedback"] = feedback.model_dump()

            result["summary"] = build_summary(feedback)

            logger.info("recommend_for_user debut: user=default top_k=10")
            try:
                recs = recommend_for_user("default", 10)["recommendations"]
                result["recommendations"] = with_poster(recs)
                logger.info("recommend_for_user fin: %d recommandations", len(recs))
            except Exception as e:
                logger.exception("recommend_for_user a échoué")
                result["recommendations_error"] = str(e)

    return result


@router.websocket("/ws/transcribe")
async def transcribe_stream(websocket: WebSocket):
    await websocket.accept()

    audio_parts: list[bytes] = []
    total_bytes = 0
    last_transcribed_bytes = 0
    bytes_per_second = SAMPLE_RATE * 2
    threshold_bytes = int(TRANSCRIBE_EVERY_SECONDS * bytes_per_second)

    try:
        while True:
            message = await websocket.receive()

            if message.get("type") == "websocket.disconnect":
                return

            if message.get("bytes") is not None:
                chunk = message["bytes"]
                audio_parts.append(chunk)
                total_bytes += len(chunk)

                if total_bytes > MAX_RECORDING_SECONDS * bytes_per_second:
                    await websocket.send_json({
                        "type": "error",
                        "message": f"Durée maximale atteinte ({MAX_RECORDING_SECONDS} secondes).",
                    })
                    await websocket.close()
                    return

                if total_bytes - last_transcribed_bytes >= threshold_bytes:
                    pcm = b"".join(audio_parts)
                    interim = await asyncio.to_thread(transcribe_pcm16, pcm, False)
                    last_transcribed_bytes = total_bytes
                    await websocket.send_json({
                        "type": "transcript",
                        "text": interim,
                        "final": False,
                    })

            elif message.get("text") is not None:
                payload = json.loads(message["text"])
                if payload.get("type") == "stop":
                    pcm = b"".join(audio_parts)

                    transcription = await asyncio.to_thread(
                        transcribe_pcm16, pcm, True
                    )
                    await websocket.send_json({
                        "type": "transcript",
                        "text": transcription,
                        "final": True,
                    })

                    voice_result = await asyncio.to_thread(
                        analyze_transcription, transcription
                    )
                    await websocket.send_json({
                        "type": "voice_result",
                        "result": voice_result,
                    })
                    await websocket.close()
                    return

    except WebSocketDisconnect:
        return
    except Exception as exc:
        try:
            await websocket.send_json({"type": "error", "message": str(exc)})
            await websocket.close()
        except Exception:
            pass
