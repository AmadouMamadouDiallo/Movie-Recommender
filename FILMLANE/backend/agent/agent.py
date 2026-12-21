"""
FilmLane — orchestration LangGraph.

Ce module orchestre les outils déjà présents dans tools.py.
Le moteur de recherche A reste inchangé.

Modes :
- text  : avis saisi au clavier
- voice : fichier audio transcrit par Faster-Whisper

Le graphe ne sauvegarde pas encore les avis dans la base de données.
Il retourne un feedback structuré qui sera connecté ensuite au stockage
et aux modèles de recommandation.
"""

from __future__ import annotations

from typing import Any, Optional, TypedDict

from langgraph.graph import END, START, StateGraph

from backend.tools.tools import (
    capture_movie_feedback,
    process_voice_feedback,
    opinion_to_rating,
)
from backend.agent.schemas import MovieFeedbackResult


class FilmLaneState(TypedDict, total=False):
    """État partagé entre les nœuds LangGraph."""

    mode: str
    movie_title: str
    opinion: str
    audio_path: str
    selected_tmdb_id: int

    # Résultat précédent : permet de confirmer un film sans
    # retranscrire une deuxième fois le fichier audio.
    previous_result: dict[str, Any]

    result: dict[str, Any]


def _text_feedback_node(state: FilmLaneState) -> FilmLaneState:
    """Traite un avis écrit et, si nécessaire, sa sélection de film."""

    result = capture_movie_feedback(
        movie_title=state.get("movie_title", ""),
        opinion=state.get("opinion", ""),
        selected_tmdb_id=state.get("selected_tmdb_id"),
    )

    if hasattr(result.get("feedback"), "model_dump"):
        result["feedback"] = result["feedback"].model_dump()

    return {"result": result}


def _voice_feedback_node(state: FilmLaneState) -> FilmLaneState:
    """Traite un audio, ou finalise le choix d'un film déjà identifié."""

    previous = state.get("previous_result")
    selected_tmdb_id = state.get("selected_tmdb_id")

    # Étape de confirmation : on réutilise la transcription et les
    # candidats précédemment calculés, sans relancer Whisper.
    if previous and selected_tmdb_id is not None:
        if previous.get("status") != "selection_required":
            return {
                "result": {
                    "status": "invalid_state",
                    "message": (
                        "Aucune sélection de film n'est en attente. "
                        "Relancez le traitement vocal."
                    ),
                }
            }

        selected_movie = next(
            (
                movie
                for movie in previous.get("candidates", [])
                if int(movie["tmdb_id"]) == int(selected_tmdb_id)
            ),
            None,
        )

        if selected_movie is None:
            return {
                "result": {
                    "status": "invalid_selection",
                    "message": "Identifiant de film invalide.",
                    "candidates": previous.get("candidates", []),
                }
            }

        opinion = previous.get("opinion")
        if not opinion:
            return {
                "result": {
                    "status": "clarification_required",
                    "message": "L'avis n'a pas été correctement extrait.",
                    "transcription": previous.get("transcription"),
                }
            }

        evaluation = opinion_to_rating(opinion)

        feedback = MovieFeedbackResult(
            tmdb_id=selected_movie["tmdb_id"],
            imdb_id=selected_movie.get("imdb_id"),
            movie_title=selected_movie["title"],
            release_year=selected_movie.get("release_year"),
            opinion=opinion,
            evaluation=evaluation,
        )

        return {
            "result": {
                "status": "success",
                "transcription": previous.get("transcription"),
                "title_mention": previous.get("title_mention"),
                "movie_title": selected_movie["title"],
                "opinion": opinion,
                "feedback": feedback.model_dump(),
            }
        }

    # Première étape : transcription, extraction et recherche.
    if not state.get("audio_path"):
        return {
            "result": {
                "status": "invalid_input",
                "message": "Le chemin du fichier audio est obligatoire.",
            }
        }

    result = process_voice_feedback(state["audio_path"])
    return {"result": result}


def _route_by_mode(state: FilmLaneState) -> str:
    mode = state.get("mode", "").strip().lower()

    if mode == "text":
        return "text_feedback"

    if mode == "voice":
        return "voice_feedback"

    return "invalid_mode"


def _invalid_mode_node(state: FilmLaneState) -> FilmLaneState:
    return {
        "result": {
            "status": "invalid_mode",
            "message": "Le mode doit être 'text' ou 'voice'.",
        }
    }


def build_film_lane_graph():
    """Construit et compile le graphe LangGraph."""

    graph = StateGraph(FilmLaneState)

    graph.add_node("text_feedback", _text_feedback_node)
    graph.add_node("voice_feedback", _voice_feedback_node)
    graph.add_node("invalid_mode", _invalid_mode_node)

    graph.add_conditional_edges(
        START,
        _route_by_mode,
        {
            "text_feedback": "text_feedback",
            "voice_feedback": "voice_feedback",
            "invalid_mode": "invalid_mode",
        },
    )

    graph.add_edge("text_feedback", END)
    graph.add_edge("voice_feedback", END)
    graph.add_edge("invalid_mode", END)

    return graph.compile()


# Instance réutilisable par le CLI puis par FastAPI.
film_lane_agent = build_film_lane_graph()


def run_text_feedback(
    movie_title: str,
    opinion: str,
    selected_tmdb_id: Optional[int] = None,
) -> dict:
    """Point d'entrée pratique pour un avis écrit."""

    state: FilmLaneState = {
        "mode": "text",
        "movie_title": movie_title,
        "opinion": opinion,
    }

    if selected_tmdb_id is not None:
        state["selected_tmdb_id"] = selected_tmdb_id

    final_state = film_lane_agent.invoke(state)
    return final_state["result"]


def run_voice_feedback(
    audio_path: str,
    selected_tmdb_id: Optional[int] = None,
    previous_result: Optional[dict] = None,
) -> dict:
    """
    Point d'entrée pratique pour un avis vocal.

    Premier appel :
        run_voice_feedback("audio/avis.wav")

    Après réception de status='selection_required' :
        run_voice_feedback(
            "audio/avis.wav",
            selected_tmdb_id=123,
            previous_result=first_result,
        )
    """

    state: FilmLaneState = {
        "mode": "voice",
        "audio_path": audio_path,
    }

    if selected_tmdb_id is not None:
        state["selected_tmdb_id"] = selected_tmdb_id

    if previous_result is not None:
        state["previous_result"] = previous_result

    final_state = film_lane_agent.invoke(state)
    return final_state["result"]
