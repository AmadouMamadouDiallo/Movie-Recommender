import logging
import random
from functools import lru_cache

from backend.config import MIN_SEED_RATING, POSTER_MODE, POSTER_SOURCE, POSTERS_DIR
from backend.database.database import get_user_feedback
from backend.model.engine import get_engine
from backend.tools.tools import load_movie_catalog
import pandas as pd

logger = logging.getLogger(__name__)


def recommend_from_seeds(seeds, top_k=10, rerank=True):
    """Recommande à partir d'une liste de seeds {tmdb_id, rating}."""
    engine = get_engine()
    return engine.recommend(seeds, top_k=top_k, rerank=rerank)


def recommend_for_user(user_id="default", top_k=10):
    """Construit les seeds depuis les évaluations utilisateur et recommande."""
    engine = get_engine()
    feedbacks = get_user_feedback(user_id)
    seeds = []
    rated_tmdb_ids = set()
    for fb in feedbacks:
        tmdb_id = fb.get("tmdb_id")
        rating = fb.get("rating")
        if tmdb_id is None or rating is None:
            continue
        rated_tmdb_ids.add(int(tmdb_id))
        if float(rating) >= MIN_SEED_RATING:
            seeds.append({"tmdb_id": int(tmdb_id), "rating": float(rating)})

    logger.info("recommend_for_user debut: user=%s nb_seeds=%d top_k=%d", user_id, len(seeds), top_k)

    if not seeds:
        logger.info("recommend_for_user fin: aucun seed valide")
        return {"recommendations": [], "ignored": []}

    result = engine.recommend(
        seeds, top_k=top_k, rerank=True, exclude_tmdb_ids=tuple(rated_tmdb_ids)
    )
    logger.info("recommend_for_user fin: %d recommandations", len(result.get("recommendations", [])))
    return result


@lru_cache(maxsize=1)
def load_local_posters():
    """Liste triée des fichiers poster_*.png dans POSTERS_DIR.

    Retourne une liste de noms de fichiers (str). Ne suppose pas qu'il y en a 400.
    """
    if not POSTERS_DIR.exists():
        return []
    files = sorted(p.name for p in POSTERS_DIR.glob("poster_*.png"))
    return files


def local_poster_url(tmdb_id):
    """Retourne un chemin relatif "images/poster_XXXX.png" ou None.

    - "stable" : même tmdb_id -> même poster (modulo taille du pool).
    - "random" : tirage sans remise quand possible.
    """
    pool = load_local_posters()
    if not pool:
        return None

    if POSTER_MODE == "random":
        name = random.choice(pool)
    else:  # "stable"
        name = pool[int(tmdb_id) % len(pool)]

    return f"images/{name}"


def with_poster(items):
    """Joint poster_path depuis le catalogue et ajoute poster_url + in_model.

    Si POSTER_SOURCE == "local" et qu'un poster local est disponible,
    poster_url pointe vers le poster local. Sinon, comportement TMDB.

    En mode "random" avec POSTER_SOURCE == "local", on tire sans remise
    (random.sample) quand len(items) <= len(pool) pour éviter les doublons
    sur une même réponse.
    """
    catalog = load_movie_catalog()
    engine = get_engine()
    poster_base = "https://image.tmdb.org/t/p/w342"
    out = []

    # Pré-calcul des posters locaux en mode random sans doublons
    local_names = None
    if POSTER_SOURCE == "local" and POSTER_MODE == "random":
        pool = load_local_posters()
        if pool:
            n = len(items)
            if n <= len(pool):
                local_names = random.sample(pool, n)
            else:
                local_names = [random.choice(pool) for _ in range(n)]

    for i, item in enumerate(items):
        tmdb_id = int(item["tmdb_id"])
        row = catalog[catalog["tmdb_id"] == tmdb_id]
        poster_path = None
        if not row.empty:
            raw = row.iloc[0].get("poster_path")
            if raw is not None and not pd.isna(raw):
                poster_path = str(raw)

        if POSTER_SOURCE == "local":
            if POSTER_MODE == "random" and local_names is not None:
                poster_url = f"images/{local_names[i]}"
            else:
                local_url = local_poster_url(tmdb_id)
                poster_url = local_url  # None si pool vide -> pas de fallback TMDB
        else:
            poster_url = f"{poster_base}{poster_path}" if poster_path else None

        out.append({
            **item,
            "poster_path": poster_path,
            "poster_url": poster_url,
            "in_model": engine.has(tmdb_id),
        })
    return out