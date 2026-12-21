
import sqlite3
from datetime import datetime, timezone

from backend.config import DB_PATH


def get_connection():
    """Ouvre une connexion SQLite."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    return connection


def init_db():
    """Crée la table des évaluations si elle n'existe pas."""

    with get_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS user_movie_feedback (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                tmdb_id INTEGER NOT NULL,
                imdb_id TEXT,
                movie_title TEXT NOT NULL,
                release_year INTEGER,
                rating INTEGER CHECK (
                    rating IS NULL OR rating BETWEEN 0 AND 5
                ),
                sentiment TEXT,
                opinion TEXT NOT NULL,
                confidence REAL,
                reason TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,

                UNIQUE(user_id, tmdb_id)
            )
        """)

        conn.commit()


def save_feedback(feedback, user_id="default"):
    """
    Enregistre une évaluation.
    Si l'utilisateur a déjà évalué ce film,
    sa note et son avis sont mis à jour.
    """

    now = datetime.now(timezone.utc).isoformat()

    evaluation = feedback.evaluation

    rating = evaluation.rating
    sentiment = evaluation.sentiment
    confidence = evaluation.confidence
    reason = evaluation.reason

    with get_connection() as conn:
        conn.execute("""
            INSERT INTO user_movie_feedback (
                user_id,
                tmdb_id,
                imdb_id,
                movie_title,
                release_year,
                rating,
                sentiment,
                opinion,
                confidence,
                reason,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)

            ON CONFLICT(user_id, tmdb_id)
            DO UPDATE SET
                imdb_id = excluded.imdb_id,
                movie_title = excluded.movie_title,
                release_year = excluded.release_year,
                rating = excluded.rating,
                sentiment = excluded.sentiment,
                opinion = excluded.opinion,
                confidence = excluded.confidence,
                reason = excluded.reason,
                updated_at = excluded.updated_at
        """, (
            user_id,
            feedback.tmdb_id,
            feedback.imdb_id,
            feedback.movie_title,
            feedback.release_year,
            rating,
            sentiment,
            feedback.opinion,
            confidence,
            reason,
            now,
            now
        ))

        conn.commit()

    return {
        "status": "saved",
        "message": "Évaluation enregistrée dans SQLite.",
        "tmdb_id": feedback.tmdb_id,
        "movie_title": feedback.movie_title
    }


def get_user_feedback(user_id="default"):
    """Récupère les évaluations d'un utilisateur."""

    with get_connection() as conn:
        rows = conn.execute("""
            SELECT *
            FROM user_movie_feedback
            WHERE user_id = ?
            ORDER BY updated_at DESC
        """, (user_id,)).fetchall()

    return [dict(row) for row in rows]
