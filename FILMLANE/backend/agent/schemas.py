
from typing import Optional, Literal

from pydantic import BaseModel, Field, field_validator


class RatingResult(BaseModel):
    """Résultat de l'analyse d'un avis par Mistral."""

    rating: Optional[int] = Field(
        default=None,
        ge=0,
        le=5,
        description="Note attribuée au film, entre 0 et 5."
    )

    sentiment: Literal[
        "positive",
        "mixed",
        "negative",
        "unclear"
    ]

    confidence: float = Field(
        ge=0.0,
        le=1.0
    )

    reason: str

    needs_clarification: bool = False


class MovieOpinionInput(BaseModel):
    """Informations saisies par l'utilisateur."""

    movie_title: str = Field(
        min_length=1,
        description="Titre du film évalué."
    )

    opinion: str = Field(
        min_length=1,
        description="Avis écrit par l'utilisateur."
    )

    @field_validator("movie_title", "opinion")
    @classmethod
    def clean_text(cls, value: str) -> str:
        value = value.strip()

        if not value:
            raise ValueError("Ce champ ne peut pas être vide.")

        return value


class MovieFeedbackResult(BaseModel):
    """Résultat complet de la saisie textuelle."""

    movie_title: str
    opinion: str
    evaluation: RatingResult


class MovieSearchResult(BaseModel):
    """Film identifié dans le catalogue."""

    tmdb_id: int
    imdb_id: str = ""
    title: str
    original_title: str = ""
    release_year: Optional[int] = None
    genres: str = ""
    similarity: float


class MovieFeedbackResult(BaseModel):
    """Résultat complet de la saisie utilisateur."""

    tmdb_id: int
    imdb_id: str = ""
    movie_title: str
    release_year: Optional[int] = None
    opinion: str
    evaluation: RatingResult


class VoiceOpinionResult(BaseModel):
    """Informations extraites d'une transcription vocale."""

    movie_title: Optional[str] = None

    opinion: Optional[str] = None

    confidence: float = Field(
        ge=0.0,
        le=1.0
    )

    needs_clarification: bool = False

    clarification_reason: Optional[str] = None

    title_mention: Optional[str] = None
