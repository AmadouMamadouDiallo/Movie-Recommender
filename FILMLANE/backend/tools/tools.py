import json
import logging
import os
import re
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

import pandas as pd
from faster_whisper import WhisperModel
from langchain_ollama import ChatOllama
from metaphone import doublemetaphone
from pydantic import ValidationError
from rapidfuzz import fuzz, process

from backend.agent.prompts import RATING_PROMPT, VOICE_EXTRACTION_PROMPT
from backend.agent.schemas import MovieFeedbackResult, MovieOpinionInput, RatingResult, VoiceOpinionResult
from backend.config import CATALOG_PATH


# ============================================================
# CONFIGURATION
# ============================================================

BASE_DIR = Path(__file__).resolve().parent

OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "mistral")
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")

WHISPER_MODEL_SIZE = os.getenv("WHISPER_MODEL", "small")
WHISPER_DEVICE = os.getenv("WHISPER_DEVICE", "cpu")
WHISPER_COMPUTE_TYPE = os.getenv("WHISPER_COMPUTE_TYPE", "int8")

DEFAULT_SEARCH_LIMIT = 5
DEFAULT_SEARCH_THRESHOLD = 65
TEXT_CANDIDATE_LIMIT = 100
PHONETIC_CANDIDATE_LIMIT = 100

llm = ChatOllama(
    model=OLLAMA_MODEL,
    base_url=OLLAMA_BASE_URL,
    temperature=0,
    format="json",
)


# ============================================================
# TOOL 1 — OPINION TO NUMERIC RATING
# ============================================================

def opinion_to_rating(opinion: str) -> RatingResult:
    """Transforme une opinion en note de 0 à 5 avec Mistral."""

    if not opinion or not opinion.strip():
        return RatingResult(
            rating=None,
            sentiment="unclear",
            confidence=0.0,
            reason="Aucun avis fourni.",
            needs_clarification=True,
        )

    messages = [
        ("system", RATING_PROMPT),
        ("human", f"Analyse cet avis : {opinion}"),
    ]

    response = llm.invoke(messages)

    try:
        data = json.loads(response.content)
        result = RatingResult.model_validate(data)

        if result.rating is None:
            result.needs_clarification = True

        return result

    except (json.JSONDecodeError, ValueError) as error:
        print("Erreur de validation de la note :", error)
        print("Réponse brute de Mistral :", response.content)

        return RatingResult(
            rating=None,
            sentiment="unclear",
            confidence=0.0,
            reason="La réponse du modèle n'a pas pu être validée.",
            needs_clarification=True,
        )


# ============================================================
# TOOL 2 — TEXTUAL MOVIE FEEDBACK
# ============================================================

def capture_movie_opinion(
    movie_title: str,
    opinion: str,
) -> Optional[MovieFeedbackResult]:
    """Valide le titre et l'avis, puis transforme l'avis en note."""

    try:
        user_input = MovieOpinionInput(
            movie_title=movie_title,
            opinion=opinion,
        )

        evaluation = opinion_to_rating(user_input.opinion)

        return MovieFeedbackResult(
            movie_title=user_input.movie_title,
            opinion=user_input.opinion,
            evaluation=evaluation,
        )

    except ValidationError as error:
        print("Erreur de saisie :")

        for issue in error.errors():
            field = issue["loc"][0]

            if field == "movie_title":
                print("- Le titre du film est obligatoire.")
            elif field == "opinion":
                print("- L'avis ne peut pas être vide.")

        return None


# ============================================================
# MOVIE CATALOG — LOADING AND PREPARATION
# ============================================================

REQUIRED_CATALOG_COLUMNS = {
    "tmdb_id", "imdb_id", "title",
    "original_title", "release_year", "genres",
}


def normalize_movie_title(title: str) -> str:
    """Normalise un titre : minuscules, accents et ponctuation supprimés."""

    if title is None or pd.isna(title):
        return ""

    text = str(title).casefold()
    text = unicodedata.normalize("NFD", text)
    text = "".join(
        char for char in text
        if unicodedata.category(char) != "Mn"
    )
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


@lru_cache(maxsize=1)
def load_movie_catalog() -> pd.DataFrame:
    """Charge le catalogue une fois et pré-calcule les index de recherche."""

    if not CATALOG_PATH.exists():
        raise FileNotFoundError(f"Catalogue introuvable : {CATALOG_PATH}")

    catalog = pd.read_csv(CATALOG_PATH)

    missing = REQUIRED_CATALOG_COLUMNS - set(catalog.columns)
    if missing:
        raise ValueError(
            "Colonnes manquantes dans movies.csv : "
            + ", ".join(sorted(missing))
        )

    catalog = catalog.copy().reset_index(drop=True)

    if "poster_path" not in catalog.columns:
        catalog["poster_path"] = None

    for column in ("title", "original_title", "imdb_id", "genres"):
        catalog[column] = catalog[column].fillna("").astype(str)

    catalog["tmdb_id"] = pd.to_numeric(
        catalog["tmdb_id"], errors="coerce"
    )
    catalog = catalog.dropna(subset=["tmdb_id"]).copy()
    catalog["tmdb_id"] = catalog["tmdb_id"].astype(int)
    catalog = catalog.drop_duplicates(subset=["tmdb_id"])
    catalog = catalog.reset_index(drop=True)

    catalog["_normalized_title"] = catalog["title"].map(
        normalize_movie_title
    )
    catalog["_normalized_original"] = catalog["original_title"].map(
        normalize_movie_title
    )
    catalog["_phonetic_title"] = catalog["title"].map(
        lambda value: " ".join(get_phonetic_codes(value))
    )
    catalog["_phonetic_original"] = catalog["original_title"].map(
        lambda value: " ".join(get_phonetic_codes(value))
    )

    return catalog


# ============================================================
# HYBRID MOVIE SEARCH
# ============================================================

@lru_cache(maxsize=100000)
def get_phonetic_codes(word: str) -> tuple:
    """Retourne une signature Double Metaphone par mot du titre."""

    normalized = normalize_movie_title(word)
    codes = []

    for token in normalized.split():
        primary, secondary = doublemetaphone(token)
        code = primary or secondary
        if code:
            codes.append(code)

    return tuple(codes)


def _common_prefix_score(code1: str, code2: str) -> float:
    """Mesure la longueur du préfixe phonétique commun."""
    if not code1 or not code2:
        return 0.0
    common = 0
    for char1, char2 in zip(code1, code2):
        if char1 != char2:
            break
        common += 1
    return 100.0 * common / max(len(code1), len(code2))


def phonetic_similarity(word1: str, word2: str) -> float:
    """
    Compare les signatures Double Metaphone sans laisser une petite
    différence interne produire artificiellement un score très élevé.
    Le préfixe commun complète la distance globale.
    """
    codes1 = get_phonetic_codes(word1)
    codes2 = get_phonetic_codes(word2)

    if not codes1 or not codes2:
        return 0.0

    pair_scores = []
    for code1 in codes1:
        best = 0.0
        for code2 in codes2:
            ratio = float(fuzz.ratio(code1, code2))
            prefix = _common_prefix_score(code1, code2)
            score = 0.45 * ratio + 0.55 * prefix
            best = max(best, score)
        pair_scores.append(best)

    return float(sum(pair_scores) / len(pair_scores))


def _token_pair_similarity(query_token: str, title_token: str) -> float:
    """Compare deux mots en combinant orthographe et phonétique."""
    text_score = float(fuzz.ratio(query_token, title_token))

    if len(query_token) <= 2 or len(title_token) <= 2:
        return text_score

    sound_score = phonetic_similarity(query_token, title_token)
    return max(text_score, sound_score)


def _query_tokens_covered(query: str, title: str, min_score: float = 75.0) -> bool:
    """Vérifie que chaque mot de la requête correspond à un mot distinct du titre."""
    query_tokens = normalize_movie_title(query).split()
    title_tokens = normalize_movie_title(title).split()

    if not query_tokens or not title_tokens:
        return False

    pair_scores = []
    for qi, query_token in enumerate(query_tokens):
        for ti, title_token in enumerate(title_tokens):
            score = _token_pair_similarity(query_token, title_token)
            if score >= min_score:
                pair_scores.append((score, qi, ti))

    pair_scores.sort(reverse=True)
    matched_query = set()
    matched_title = set()

    for score, qi, ti in pair_scores:
        if qi in matched_query or ti in matched_title:
            continue
        matched_query.add(qi)
        matched_title.add(ti)

    return len(matched_query) == len(query_tokens)


def _token_coverage_score(query: str, title: str) -> float:
    """Couverture textuelle pure des mots de la requête."""
    query_tokens = normalize_movie_title(query).split()
    title_tokens = normalize_movie_title(title).split()

    if not query_tokens or not title_tokens:
        return 0.0

    best_scores = []
    for query_token in query_tokens:
        best = max(
            (float(fuzz.ratio(query_token, title_token)) for title_token in title_tokens),
            default=0.0,
        )
        best_scores.append(best)

    return float(sum(best_scores) / len(best_scores))


def _title_text_score(query: str, title: str) -> float:
    """Score orthographique indépendant de la phonétique."""
    query_norm = normalize_movie_title(query)
    title_norm = normalize_movie_title(title)

    if not query_norm or not title_norm or len(title_norm) < 3:
        return 0.0

    ratio_score = float(fuzz.ratio(query_norm, title_norm))
    token_sort_score = float(fuzz.token_sort_ratio(query_norm, title_norm))
    coverage_score = _token_coverage_score(query_norm, title_norm)

    score = (
        0.25 * ratio_score
        + 0.15 * token_sort_score
        + 0.60 * coverage_score
    )

    query_tokens = query_norm.split()
    if len(query_tokens) >= 2:
        matched = sum(
            1 for token in query_tokens
            if max(
                (fuzz.ratio(token, title_token) for title_token in title_norm.split()),
                default=0,
            ) >= 75
        )
        coverage_ratio = matched / len(query_tokens)
        if coverage_ratio < 0.5:
            score *= 0.70
        elif coverage_ratio < 1.0:
            score *= 0.88

    return float(score)


def hybrid_similarity(query: str, title: str) -> tuple:
    """
    Combine le texte et la phonétique.
    La phonétique aide à classer les erreurs de transcription, mais le
    préfixe phonétique commun limite les collisions de Double Metaphone.
    """
    query_tokens = normalize_movie_title(query).split()
    title_tokens = normalize_movie_title(title).split()

    if not query_tokens or not title_tokens:
        return 0.0, "none"

    if not _query_tokens_covered(query, title):
        return 0.0, "none"

    text_score = _title_text_score(query, title)
    sound_score = phonetic_similarity(query, title)

    if len(query_tokens) == 1 and len(title_tokens) == 1:
        query_codes = get_phonetic_codes(query)
        title_codes = get_phonetic_codes(title)

        if query_codes and title_codes:
            shorter = min(len(query_tokens[0]), len(title_tokens[0]))
            longer = max(len(query_tokens[0]), len(title_tokens[0]))
            length_ratio = shorter / longer

            if sound_score >= 55 and length_ratio >= 0.50:
                score = 0.60 * text_score + 0.40 * sound_score
                return round(score, 2), "hybrid"

    if len(query_tokens) >= 2 and sound_score >= 65:
        score = 0.70 * text_score + 0.30 * sound_score
        return round(score, 2), "hybrid"

    if text_score >= 45:
        return round(text_score, 2), "text"

    return round(text_score, 2), "text"


@lru_cache(maxsize=1)
def _get_search_index():
    """
    Construit les index textuels et phonétiques complets une seule fois.
    Chaque entrée conserve l'index de la ligne du catalogue correspondante.
    """

    catalog = load_movie_catalog()

    text_choices = []
    text_row_indices = []
    phonetic_choices = []
    phonetic_row_indices = []

    token_choices = []
    token_row_indices = []
    phonetic_token_choices = []
    phonetic_token_row_indices = []

    for index, row in catalog.iterrows():
        for column in ("_normalized_title", "_normalized_original"):
            value = row[column]
            if value and len(value) >= 3:
                text_choices.append(value)
                text_row_indices.append(index)

                for token in set(value.split()):
                    if len(token) >= 3:
                        token_choices.append(token)
                        token_row_indices.append(index)

        for column in ("_phonetic_title", "_phonetic_original"):
            value = row[column]
            if value:
                phonetic_choices.append(value)
                phonetic_row_indices.append(index)

                for code in set(value.split()):
                    if len(code) >= 2:
                        phonetic_token_choices.append(code)
                        phonetic_token_row_indices.append(index)

    return (
        text_choices,
        text_row_indices,
        phonetic_choices,
        phonetic_row_indices,
        token_choices,
        token_row_indices,
        phonetic_token_choices,
        phonetic_token_row_indices,
    )


def _build_search_candidates(query: str, catalog: pd.DataFrame) -> set:
    """Génère les candidats par titre complet et par mot, en texte et phonétique."""

    normalized_query = normalize_movie_title(query)
    query_tokens = normalized_query.split()

    if len(normalized_query) < 2:
        return set()

    (
        text_choices,
        text_row_indices,
        phonetic_choices,
        phonetic_row_indices,
        token_choices,
        token_row_indices,
        phonetic_token_choices,
        phonetic_token_row_indices,
    ) = _get_search_index()

    candidate_indices = set()

    # 1. Recherche sur les titres complets.
    text_matches = process.extract(
        normalized_query,
        text_choices,
        scorer=fuzz.WRatio,
        limit=250,
        score_cutoff=35,
    )

    for _choice, _score, choice_index in text_matches:
        candidate_indices.add(text_row_indices[choice_index])

    # 2. Recherche mot par mot : utile pour "dark nait" et "amelie poulain".
    for token in query_tokens:
        if len(token) < 3:
            continue

        token_matches = process.extract(
            token,
            token_choices,
            scorer=fuzz.ratio,
            limit=60,
            score_cutoff=65,
        )

        for _choice, _score, choice_index in token_matches:
            candidate_indices.add(token_row_indices[choice_index])

    # 3. Recherche phonétique sur les titres complets.
    query_signature = " ".join(get_phonetic_codes(query))

    if query_signature and phonetic_choices:
        phonetic_matches = process.extract(
            query_signature,
            phonetic_choices,
            scorer=fuzz.ratio,
            limit=400,
            score_cutoff=55,
        )

        for _choice, _score, choice_index in phonetic_matches:
            candidate_indices.add(phonetic_row_indices[choice_index])

    # 4. Recherche phonétique mot par mot.
    for token in query_tokens:
        if len(token) < 3:
            continue

        token_codes = get_phonetic_codes(token)
        if not token_codes:
            continue

        phonetic_token_matches = process.extract(
            token_codes[0],
            phonetic_token_choices,
            scorer=fuzz.ratio,
            limit=300,
            score_cutoff=65,
        )

        for _choice, _score, choice_index in phonetic_token_matches:
            candidate_indices.add(phonetic_token_row_indices[choice_index])

    return candidate_indices


def _movie_result(row: pd.Series, score: float, match_type: str) -> dict:
    """Construit un résultat public sans les colonnes internes."""

    year = row["release_year"]

    return {
        "tmdb_id": int(row["tmdb_id"]),
        "imdb_id": row["imdb_id"] or None,
        "title": row["title"],
        "original_title": row["original_title"],
        "release_year": int(year) if pd.notna(year) else None,
        "genres": row["genres"],
        "poster_path": None if pd.isna(row.get("poster_path")) else str(row["poster_path"]),
        "similarity": round(float(score), 2),
        "match_type": match_type,
    }


def search_movie(
    query: str,
    limit: int = DEFAULT_SEARCH_LIMIT,
    threshold: int = DEFAULT_SEARCH_THRESHOLD,
) -> list:
    """
    Recherche un film dans le catalogue.

    Étapes :
    1. Normalisation et correspondance exacte.
    2. Génération de candidats textuels et phonétiques.
    3. Score hybride plus strict.
    4. Déduplication par TMDB ID et classement.

    Le score est une mesure de similarité, pas une probabilité.
    """

    if not isinstance(query, str) or not query.strip() or limit <= 0:
        return []

    query = query.strip()
    normalized_query = normalize_movie_title(query)

    if len(normalized_query) < 2:
        return []

    catalog = load_movie_catalog()

    exact_mask = (
        (catalog["_normalized_title"] == normalized_query)
        | (catalog["_normalized_original"] == normalized_query)
    )
    exact_matches = catalog[exact_mask]

    if not exact_matches.empty:
        exact_rows = exact_matches.copy()

        # En cas de plusieurs films portant exactement le même titre,
        # on conserve les différentes entrées pour laisser l'utilisateur
        # choisir la bonne version.
        exact_rows["_year_sort"] = pd.to_numeric(
            exact_rows["release_year"], errors="coerce"
        )
        exact_rows = exact_rows.sort_values(
            "_year_sort", ascending=False, na_position="last"
        )

        return [
            _movie_result(row, 100.0, "exact")
            for _, row in exact_rows.head(limit).iterrows()
        ]

    candidate_indices = _build_search_candidates(query, catalog)

    if not candidate_indices:
        return []

    scored = []

    for index in candidate_indices:
        row = catalog.iloc[index]

        title_score, title_type = hybrid_similarity(query, row["title"])
        original_score, original_type = hybrid_similarity(
            query, row["original_title"]
        )

        if original_score > title_score:
            score, match_type = original_score, original_type
        else:
            score, match_type = title_score, title_type

        if score >= threshold:
            scored.append((index, score, match_type))

    scored.sort(key=lambda item: item[1], reverse=True)

    results = []
    seen_tmdb_ids = set()

    for index, score, match_type in scored:
        row = catalog.iloc[index]
        tmdb_id = int(row["tmdb_id"])

        if tmdb_id in seen_tmdb_ids:
            continue

        seen_tmdb_ids.add(tmdb_id)
        results.append(_movie_result(row, score, match_type))

        if len(results) >= limit:
            break

    return results


def search_movie_from_queries(
    queries: list,
    limit: int = DEFAULT_SEARCH_LIMIT,
    threshold: int = DEFAULT_SEARCH_THRESHOLD,
) -> list:
    """
    Recherche avec plusieurs formulations d'un même titre, puis fusionne
    les résultats par TMDB ID. Une correspondance retrouvée par plusieurs
    formulations reçoit un léger bonus de consensus.
    """
    cleaned_queries = []
    seen_queries = set()

    for query in queries:
        if not isinstance(query, str) or not query.strip():
            continue
        normalized = normalize_movie_title(query)
        if normalized and normalized not in seen_queries:
            seen_queries.add(normalized)
            cleaned_queries.append(query.strip())

    if not cleaned_queries:
        return []

    merged = {}
    for query in cleaned_queries:
        for movie in search_movie(query, limit=max(limit * 3, 10), threshold=threshold):
            tmdb_id = movie["tmdb_id"]
            if tmdb_id not in merged:
                merged[tmdb_id] = {
                    **movie,
                    "_query_hits": 1,
                    "_score_sum": float(movie["similarity"]),
                }
            else:
                merged[tmdb_id]["_query_hits"] += 1
                merged[tmdb_id]["_score_sum"] += float(movie["similarity"])
                merged[tmdb_id]["similarity"] = max(
                    merged[tmdb_id]["similarity"],
                    movie["similarity"],
                )

    results = []
    for movie in merged.values():
        hits = movie.pop("_query_hits")
        score_sum = movie.pop("_score_sum")
        # Bonus plafonné : le consensus aide sans écraser le score initial.
        consensus_bonus = min(4.0, max(0, hits - 1) * 2.0)
        movie["similarity"] = round(
            min(100.0, float(movie["similarity"]) + consensus_bonus),
            2,
        )
        if hits > 1:
            movie["match_type"] = "multi_query"
        results.append(movie)

    results.sort(key=lambda item: item["similarity"], reverse=True)
    return results[:limit]


# ============================================================
# TEXT FEEDBACK — SEARCH, SELECTION, RATING
# ============================================================

def capture_movie_feedback(
    movie_title: str,
    opinion: str,
    selected_tmdb_id: Optional[int] = None,
) -> dict:
    """Recherche le film, vérifie la sélection, puis analyse l'avis."""
    logger.info("capture_movie_feedback debut: title=%r selected_tmdb_id=%s", movie_title, selected_tmdb_id)

    try:
        user_input = MovieOpinionInput(
            movie_title=movie_title,
            opinion=opinion,
        )
    except ValidationError as error:
        logger.info("capture_movie_feedback fin: invalid_input")
        return {"status": "invalid_input", "errors": error.errors()}

    candidates = search_movie(user_input.movie_title)

    if not candidates:
        logger.info("capture_movie_feedback fin: movie_not_found")
        return {
            "status": "movie_not_found",
            "message": "Aucun film correspondant trouvé.",
        }

    if selected_tmdb_id is None:
        logger.info("capture_movie_feedback fin: selection_required (%d candidats)", len(candidates))
        return {
            "status": "selection_required",
            "candidates": candidates,
        }

    selected_movie = next(
        (
            movie for movie in candidates
            if movie["tmdb_id"] == selected_tmdb_id
        ),
        None,
    )

    if selected_movie is None:
        logger.info("capture_movie_feedback fin: invalid_selection")
        return {
            "status": "invalid_selection",
            "message": "Identifiant de film invalide.",
        }

    evaluation = opinion_to_rating(user_input.opinion)

    result = MovieFeedbackResult(
        tmdb_id=selected_movie["tmdb_id"],
        imdb_id=selected_movie["imdb_id"],
        movie_title=selected_movie["title"],
        release_year=selected_movie["release_year"],
        opinion=user_input.opinion,
        evaluation=evaluation,
    )

    logger.info("capture_movie_feedback fin: success (tmdb_id=%s rating=%s)", selected_movie["tmdb_id"], evaluation.rating)
    return {"status": "success", "feedback": result}


# ============================================================
# TOOL 3 — VOICE OPINION EXTRACTION
# ============================================================

def extract_voice_opinion(transcription: str) -> VoiceOpinionResult:
    """Extrait le titre, la mention originale et l'avis de la transcription."""

    if not transcription or not transcription.strip():
        return VoiceOpinionResult(
            movie_title=None,
            title_mention=None,
            opinion=None,
            confidence=0.0,
            needs_clarification=True,
            clarification_reason="La transcription est vide.",
        )

    messages = [
        ("system", VOICE_EXTRACTION_PROMPT),
        ("human", f"Voici la transcription à analyser :\n{transcription}"),
    ]

    response = llm.invoke(messages)

    try:
        data = json.loads(response.content)
        result = VoiceOpinionResult.model_validate(data)

        if not result.opinion:
            result.needs_clarification = True
            if not result.clarification_reason:
                result.clarification_reason = (
                    "L'avis sur le film doit être précisé."
                )

        if not result.movie_title and not result.title_mention:
            result.needs_clarification = True
            if not result.clarification_reason:
                result.clarification_reason = (
                    "Le titre du film n'a pas été identifié."
                )

        return result

    except (json.JSONDecodeError, ValueError) as error:
        print("Erreur d'extraction :", error)
        print("Réponse brute :", response.content)

        return VoiceOpinionResult(
            movie_title=None,
            title_mention=None,
            opinion=None,
            confidence=0.0,
            needs_clarification=True,
            clarification_reason=(
                "Impossible d'extraire correctement "
                "les informations de la transcription."
            ),
        )


# ============================================================
# TOOL 3A — AUDIO TRANSCRIPTION
# ============================================================

@lru_cache(maxsize=1)
def load_whisper_model() -> WhisperModel:
    """Charge Faster-Whisper une seule fois en mémoire."""

    return WhisperModel(
        WHISPER_MODEL_SIZE,
        device=WHISPER_DEVICE,
        compute_type=WHISPER_COMPUTE_TYPE,
    )


def transcribe_audio(audio_path: str) -> str:
    """Transcrit un fichier audio en français."""

    path = Path(audio_path)

    if not path.is_absolute():
        path = BASE_DIR / path

    if not path.exists():
        raise FileNotFoundError(
            f"Fichier audio introuvable : {path}"
        )

    model = load_whisper_model()

    segments, _info = model.transcribe(
        str(path),
        language="fr",
        beam_size=5,
        vad_filter=True,
    )

    transcription = " ".join(
        segment.text.strip() for segment in segments
    ).strip()

    if not transcription:
        raise ValueError(
            "Aucune parole détectée dans le fichier audio."
        )

    return transcription


# ============================================================
# TOOL 3B — COMPLETE VOICE FEEDBACK PIPELINE
# ============================================================

def process_voice_feedback(audio_path: str) -> dict:
    """
    Pipeline vocal :
    transcription -> extraction -> recherche -> confirmation.
    """

    try:
        transcription = transcribe_audio(audio_path)
    except (FileNotFoundError, ValueError) as error:
        return {
            "status": "transcription_error",
            "message": str(error),
        }

    extraction = extract_voice_opinion(transcription)

    extracted_data = {
        "transcription": transcription,
        "title_mention": extraction.title_mention,
        "movie_title": extraction.movie_title,
        "opinion": extraction.opinion,
        "confidence": extraction.confidence,
    }

    if not extraction.opinion:
        return {
            "status": "clarification_required",
            **extracted_data,
            "reason": (
                extraction.clarification_reason
                or "L'avis sur le film n'a pas été identifié."
            ),
        }

    # On recherche à la fois le titre proposé par Mistral et la mention
    # telle qu'elle a été prononcée. Cela évite de dépendre d'une seule
    # correction du LLM.
    search_queries = [
        extraction.movie_title,
        extraction.title_mention,
    ]
    search_query = extraction.movie_title or extraction.title_mention

    if not search_query:
        return {
            "status": "clarification_required",
            **extracted_data,
            "reason": "Le titre du film n'a pas été identifié.",
        }

    candidates = search_movie_from_queries(search_queries)

    if not candidates:
        return {
            "status": "movie_not_found",
            **extracted_data,
            "search_query": search_query,
            "search_queries": [q for q in search_queries if q],
            "message": "Aucun film correspondant trouvé.",
        }

    return {
        "status": "selection_required",
        **extracted_data,
        "search_query": search_query,
        "search_queries": [q for q in search_queries if q],
        "candidates": candidates,
    }
