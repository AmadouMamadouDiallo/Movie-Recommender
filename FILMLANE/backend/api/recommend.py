import logging

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from typing import Literal, Optional

from backend.services.recommender_service import (
    recommend_from_seeds,
    recommend_for_user,
    with_poster,
)
from backend.services.feedback_summary import build_summary
from backend.agent.agent import run_text_feedback
from backend.database.database import save_feedback
from backend.agent.schemas import MovieFeedbackResult, RatingResult

logger = logging.getLogger(__name__)
router = APIRouter()


class SeedItem(BaseModel):
    tmdb_id: int
    rating: float


class RecommendRequest(BaseModel):
    seeds: list[SeedItem]
    top_k: Literal[10, 20] = 10
    rerank: bool = True


class TextFeedbackRequest(BaseModel):
    movie_title: str
    opinion: str
    selected_tmdb_id: Optional[int] = None


@router.post("/api/recommend")
def recommend_endpoint(payload: RecommendRequest):
    seeds = [s.model_dump() for s in payload.seeds]
    try:
        result = recommend_from_seeds(seeds, top_k=payload.top_k, rerank=payload.rerank)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    result["recommendations"] = with_poster(result["recommendations"])
    return result


@router.post("/api/agent/text")
def agent_text(payload: TextFeedbackRequest):
    result = run_text_feedback(
        payload.movie_title, payload.opinion, payload.selected_tmdb_id
    )

    if result.get("status") == "success":
        feedback_dict = result.get("feedback")
        if feedback_dict is not None:
            try:
                evaluation = RatingResult(**feedback_dict["evaluation"])
                feedback_obj = MovieFeedbackResult(
                    tmdb_id=feedback_dict["tmdb_id"],
                    imdb_id=feedback_dict.get("imdb_id"),
                    movie_title=feedback_dict["movie_title"],
                    release_year=feedback_dict.get("release_year"),
                    opinion=feedback_dict["opinion"],
                    evaluation=evaluation,
                )
                save_feedback(feedback_obj, "default")

                result["summary"] = build_summary(feedback_dict)

                recs = recommend_for_user("default", 10)["recommendations"]
                result["recommendations"] = with_poster(recs)
            except Exception as e:
                logger.exception("recommend_for_user a échoué")
                result["recommendations_error"] = str(e)

    return result