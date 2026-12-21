/* FilmLane - Couche API vers le backend FastAPI */
/* Toutes les requêtes sont sur la même origine, pas de CORS. */

const API_BASE = ""; // même origine

async function _fetchJson(path, options = {}) {
  const res = await fetch(API_BASE + path, {
    headers: { "Content-Type": "application/json", ...options.headers },
    ...options,
  });
  if (!res.ok) {
    const text = await res.text().catch(() => "");
    throw new Error(`API ${path} ${res.status}: ${text}`);
  }
  return res.json();
}

/** Recherche de films par texte (tmdb_id, title, poster_url, genres, year, score, in_model) */
async function searchMovies(q) {
  if (!q || !q.trim()) return [];
  const data = await _fetchJson(`/api/movies/search?q=${encodeURIComponent(q.trim())}`);
  return Array.isArray(data) ? data : [];
}

/** Films populaires (page d'accueil) */
async function popularMovies() {
  const data = await _fetchJson("/api/movies/popular");
  return Array.isArray(data) ? data : [];
}

/** Recommandations par seeds [{tmdb_id, rating}] */
async function recommend(seeds, topK = 10, rerank = true) {
  const payload = {
    seeds: Array.isArray(seeds) ? seeds : [],
    top_k: Math.min(Math.max(topK, 1), 50),
    rerank: !!rerank,
  };
  const data = await _fetchJson("/api/recommend", {
    method: "POST",
    body: JSON.stringify(payload),
  });
  return data || {};
}

/** Avis texte envoyé à l'agent puis sauvegardé (POST /api/agent/text) */
async function agentText(movieTitle, opinion, selectedTmdbId) {
  const data = await _fetchJson("/api/agent/text", {
    method: "POST",
    body: JSON.stringify({
      movie_title: movieTitle,
      opinion,
      selected_tmdb_id: selectedTmdbId,
    }),
  });
  return data || {};
}

/** Transforme un objet film backend en objet compatible avec le rendu existant. */
function toFilm(m) {
  if (!m) return null;
  return {
    id: m.tmdb_id,
    title: m.title || "",
    genre: m.genres || m.genre || "",
    year: m.year || "",
    image: m.poster_url || "images/movie-1.png",
    rating: m.score != null ? m.score : 0,
    _raw: m,
  };
}

// Exposition pour les scripts classiques (recommendations.js, voice.js)
window.FilmLaneAPI = { searchMovies, popularMovies, recommend, agentText, toFilm };
