from fastapi import APIRouter, Query

from backend.tools.tools import search_movie
from backend.services.recommender_service import with_poster
from backend.model.engine import get_engine

router = APIRouter()


@router.get("/api/movies/search")
def search_movies(q: str = Query(...), limit: int = Query(10, le=20)):
    results = search_movie(q, limit=limit)
    return with_poster(results)


@router.get("/api/movies/popular")
def popular_movies(n: int = Query(10)):
    engine = get_engine()
    results = engine.popular(n)
    return with_poster(results)