"""Construction d'un résumé de feedback unifié (voix et texte)."""

from backend.agent.schemas import MovieFeedbackResult
from backend.config import MIN_SEED_RATING


def build_summary(feedback) -> dict:
    """Construit un dictionnaire de résumé à partir d'un objet Pydantic ou d'un dict.

    Retourne :
        movie, year, score, sentiment, confidence, opinion
        score vaut None si evaluation.rating est None.
    """
    if hasattr(feedback, "model_dump"):
        data = feedback.model_dump()
    elif isinstance(feedback, dict):
        data = feedback
    else:
        data = {}

    evaluation = data.get("evaluation")
    if evaluation is None:
        evaluation = {}
    elif hasattr(evaluation, "model_dump"):
        evaluation = evaluation.model_dump()

    score = evaluation.get("rating") if isinstance(evaluation, dict) else None

    return {
        "movie": data.get("movie_title"),
        "year": data.get("release_year"),
        "score": score,
        "sentiment": evaluation.get("sentiment") if isinstance(evaluation, dict) else None,
        "confidence": evaluation.get("confidence") if isinstance(evaluation, dict) else None,
        "opinion": data.get("opinion"),
        "note_ignoree": score is None or score < MIN_SEED_RATING,
    }
