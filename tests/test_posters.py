"""Tests du système de posters locaux (mode stable / random)."""

import logging
import sys
from pathlib import Path

import pytest

FILMLANE_DIR = Path(__file__).resolve().parent.parent / "FILMLANE"
sys.path.insert(0, str(FILMLANE_DIR))

from backend.services import recommender_service  # noqa: E402

logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")


@pytest.fixture
def poster_pool(tmp_path, monkeypatch):
    """Crée un dossier temporaire avec 5 posters et monkeypatch POSTERS_DIR."""
    images_dir = tmp_path / "images"
    images_dir.mkdir()
    for i in range(1, 6):
        (images_dir / f"poster_000{i}.png").write_bytes(b"fake-png")

    monkeypatch.setattr(recommender_service, "POSTERS_DIR", images_dir)
    # Recharger la fonction avec le nouveau POSTERS_DIR (lru_cache est lié à la fonction)
    recommender_service.load_local_posters.cache_clear()
    return images_dir


def test_local_poster_url_stable_same_tmdb_same_url(poster_pool):
    """Mode stable : même tmdb_id appelé deux fois -> même URL."""
    recommender_service.POSTER_MODE = "stable"
    recommender_service.POSTER_SOURCE = "local"
    recommender_service.load_local_posters.cache_clear()

    url1 = recommender_service.local_poster_url(27205)
    url2 = recommender_service.local_poster_url(27205)

    assert url1 is not None
    assert url1 == url2
    assert url1.startswith("images/poster_")
    assert url1.endswith(".png")


def test_local_poster_url_random_distinct(poster_pool):
    """Mode random avec 10 items <= pool de 5... non, pool de 5 < 10.
    Test avec 3 items <= pool de 5 : pas de doublons."""
    recommender_service.POSTER_MODE = "random"
    recommender_service.POSTER_SOURCE = "local"
    recommender_service.load_local_posters.cache_clear()

    items = [{"tmdb_id": i} for i in range(3)]
    result = recommender_service.with_poster(items)
    urls = [r["poster_url"] for r in result]

    assert all(u is not None for u in urls)
    assert all(u.startswith("images/poster_") for u in urls)
    assert len(set(urls)) == 3, f"Pas de doublons attendus avec 3 items <= pool 5, obtenu {urls}"


def test_local_poster_url_empty_folder_none(poster_pool, monkeypatch):
    """Dossier vide -> poster_url None, pas d'exception."""
    empty_dir = poster_pool.parent / "empty_images"
    empty_dir.mkdir()
    monkeypatch.setattr(recommender_service, "POSTERS_DIR", empty_dir)
    recommender_service.load_local_posters.cache_clear()

    recommender_service.POSTER_MODE = "stable"
    recommender_service.POSTER_SOURCE = "local"

    url = recommender_service.local_poster_url(27205)
    assert url is None

    # with_poster ne doit pas lever d'exception
    items = [{"tmdb_id": 27205, "title": "Test"}]
    result = recommender_service.with_poster(items)
    assert result[0]["poster_url"] is None
    # poster_path reste la valeur du catalogue (indépendant de POSTER_SOURCE)


def test_load_local_posters_returns_sorted_names(poster_pool):
    """load_local_posters retourne les noms triés, sans supposer 400."""
    recommender_service.load_local_posters.cache_clear()
    names = recommender_service.load_local_posters()

    assert names == ["poster_0001.png", "poster_0002.png", "poster_0003.png",
                     "poster_0004.png", "poster_0005.png"]
    assert len(names) == 5  # pas 400, juste ce qu'il y a
