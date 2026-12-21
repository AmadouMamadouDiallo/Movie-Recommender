/* FilmLane - Recherche, notation, recommandations (API backend) */
document.addEventListener("DOMContentLoaded", () => {
  const { searchMovies, popularMovies, recommend, agentText, toFilm } = window.FilmLaneAPI || {};

  const searchInput = document.getElementById("search-input");
  const btnMic = document.getElementById("btn-mic");
  const moviesContainer = document.getElementById("movies-grid");
  const searchEmpty = document.getElementById("search-empty");
  const autocompleteList = document.getElementById("autocomplete-list");
  const overlayRating = document.getElementById("overlay-rating");
  const overlayReco   = document.getElementById("overlay-reco");
  const closeRating = document.getElementById("close-rating");
  const closeReco   = document.getElementById("close-reco");
  const btnSeeReco  = document.getElementById("btn-see-reco");
  const btnSendOpinion = document.getElementById("btn-send-opinion");
  const opinionText = document.getElementById("opinion-text");
  const opinionResult = document.getElementById("opinion-result");
  const starsContainer = document.getElementById("stars");
  const ratingResult   = document.getElementById("rating-result");
  const currentMovieTitle = document.getElementById("current-movie-title");
  const currentMovieImg   = document.getElementById("current-movie-img");
  const recoGrid   = document.getElementById("reco-grid");
  const recoTitle  = document.getElementById("reco-title");
  const recoMovie  = document.getElementById("reco-movie");
  const recoRating = document.getElementById("reco-rating");
  const recoIgnored = document.getElementById("reco-ignored");
  const recoKSelect = document.getElementById("reco-k");

  let selectedRating = 0;
  let currentMovie   = null;
  let debounceTimer  = null;

  // Seeds persistés en sessionStorage : { [tmdb_id]: rating }
  const SEEDS_KEY = "filmlane_seeds";
  function getSeeds() {
    try { return JSON.parse(sessionStorage.getItem(SEEDS_KEY) || "{}"); } catch { return {}; }
  }
  function saveSeeds(seeds) {
    sessionStorage.setItem(SEEDS_KEY, JSON.stringify(seeds));
  }

  // ---------- Render avec DocumentFragment (performance) ----------
  function renderMovies(films) {
    if (!moviesContainer) return;
    moviesContainer.innerHTML = "";
    if (films.length === 0) {
      if (searchEmpty) searchEmpty.style.display = "block";
      if (autocompleteList) autocompleteList.classList.remove("show");
      return;
    }
    if (searchEmpty) searchEmpty.style.display = "none";
    if (autocompleteList) autocompleteList.classList.remove("show");

    const fragment = document.createDocumentFragment();
    films.forEach((film) => {
      const card = document.createElement("article");
      card.className = "movie-card-dynamic";
      card.innerHTML = `<div class="card-img"><img src="${film.image}" alt="${film.title}" loading="lazy" onerror="this.src='images/movie-1.png'"></div><div class="card-info"><h3 class="card-title">${film.title}</h3><div class="card-meta"><span>${film.year}</span><span class="card-rating">${film.rating} / 5</span></div><span style="font-size:12px;color:#bdbdbd;display:block;margin-top:4px;">${film.genre}</span></div>`;
      card.style.cursor = "pointer";
      card.addEventListener("click", () => openRatingModal(film));
      fragment.appendChild(card);
    });
    moviesContainer.appendChild(fragment);
  }

  // ---------- Afficher l'autocomplete ----------
  function showAutocomplete(films, q) {
    if (!autocompleteList) return;
    autocompleteList.innerHTML = "";
    if (!q || films.length === 0) {
      autocompleteList.classList.remove("show");
      return;
    }
    const top = films.slice(0, 6);
    const fragment = document.createDocumentFragment();
    top.forEach((film) => {
      const li = document.createElement("li");
      li.className = "autocomplete-item";
      li.innerHTML = `<img src="${film.image}" alt="${film.title}" loading="lazy" onerror="this.src='images/movie-1.png'"><div class="autocomplete-item-info"><div class="autocomplete-item-title">${film.title}</div><div class="autocomplete-item-meta">${film.genre} &#8226; ${film.year}</div></div>`;
      li.addEventListener("click", (ev) => {
        ev.preventDefault();
        ev.stopPropagation();
        if (searchInput) searchInput.value = film.title;
        autocompleteList.classList.remove("show");
        renderMovies([film]);
      });
      fragment.appendChild(li);
    });
    autocompleteList.appendChild(fragment);
    autocompleteList.classList.add("show");
  }

  // ---------- Fermer autocomplete au clic dehors ----------
  document.addEventListener("click", (e) => {
    if (!autocompleteList) return;
    if (!searchInput.contains(e.target) && !autocompleteList.contains(e.target)) {
      autocompleteList.classList.remove("show");
    }
  });

  // ---------- Recherche texte avec debounce (API) ----------
  if (searchInput) {
    searchInput.addEventListener("input", async (e) => {
      const q = e.target.value.toLowerCase().trim();
      clearTimeout(debounceTimer);
      debounceTimer = setTimeout(async () => {
        if (!q) {
          try {
            const popular = await popularMovies();
            renderMovies(popular.map(toFilm));
          } catch (err) {
            console.warn("popularMovies failed", err);
            renderMovies([]);
          }
          if (autocompleteList) autocompleteList.classList.remove("show");
          return;
        }
        try {
          const results = await searchMovies(q);
          const films = results.map(toFilm);
          renderMovies(films);
          showAutocomplete(films, q);
        } catch (err) {
          console.warn("searchMovies failed", err);
          renderMovies([]);
        }
      }, 150);
    });
  }

  // ---------- Recherche vocale (Web Speech API) ----------
  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  let recognition = null;
  if (SpeechRecognition && btnMic) {
    recognition = new SpeechRecognition();
    recognition.lang = "fr-FR";
    recognition.interimResults = false;
    recognition.maxAlternatives = 1;
    btnMic.addEventListener("click", () => {
      if (recognition) {
        recognition.start();
        btnMic.classList.add("listening");
        btnMic.title = "Dites le titre du film...";
      }
    });
    recognition.onresult = async (event) => {
      const transcript = event.results[0][0].transcript;
      if (searchInput) searchInput.value = transcript;
      const q = transcript.toLowerCase().trim();
      clearTimeout(debounceTimer);
      debounceTimer = setTimeout(async () => {
        try {
          const results = await searchMovies(q);
          const films = results.map(toFilm);
          renderMovies(films);
          showAutocomplete(films, q);
        } catch (err) {
          console.warn("searchMovies (voice) failed", err);
          renderMovies([]);
        }
      }, 150);
    };
    recognition.onend = () => { if (btnMic) btnMic.classList.remove("listening"); };
    recognition.onerror = () => { if (btnMic) btnMic.classList.remove("listening"); };
  } else if (btnMic) {
    btnMic.style.display = "none";
    if (searchInput) searchInput.placeholder = "Rechercher... (micro non supporte)";
  }

  // ---------- Modal notation 5 etoiles ----------
  function openRatingModal(film) {
    currentMovie = film;
    selectedRating = 0;
    if (currentMovieTitle) currentMovieTitle.textContent = film.title;
    if (currentMovieImg) { currentMovieImg.src = film.image; currentMovieImg.alt = film.title; }
    if (ratingResult) ratingResult.textContent = "Aucune note sélectionnée";
    if (starsContainer) {
      starsContainer.querySelectorAll("input[type='radio']").forEach(r => r.checked = false);
      starsContainer.querySelectorAll("label").forEach(l => {
        l.style.color = "#444";
        l.style.textShadow = "none";
      });
    }
    if (overlayRating) overlayRating.classList.add("open");
  }

  function setupStars() {
    if (!starsContainer) return;
    const radios = starsContainer.querySelectorAll("input[type='radio']");
    const labels = starsContainer.querySelectorAll("label");

    function updateStars(rating) {
      labels.forEach((l, i) => {
        const on = i < rating;
        l.style.color = on ? "#e2d703" : "#444";
        l.style.textShadow = on ? "0 0 10px rgba(226,215,3,0.8)" : "none";
      });
    }

    radios.forEach((radio, idx) => {
      radio.addEventListener("change", () => {
        selectedRating = parseInt(radio.value, 10);
        if (ratingResult) ratingResult.textContent = "Note sélectionnée : " + selectedRating + " étoile" + (selectedRating > 1 ? "s" : "");
        updateStars(selectedRating);
      });
      radio.addEventListener("mouseenter", () => updateStars(idx + 1));
      radio.addEventListener("mouseleave", () => updateStars(selectedRating));
    });

    updateStars(0);
  }

  if (closeRating && overlayRating) {
    closeRating.addEventListener("click", () => {
      overlayRating.classList.remove("open");
      currentMovie = null;
    });
  }

  if (btnSeeReco) {
    btnSeeReco.addEventListener("click", async () => {
      if (!currentMovie || selectedRating === 0) {
        alert("Veuillez selectionner une note avant de continuer.");
        return;
      }
      const seeds = getSeeds();
      seeds[String(currentMovie.id)] = selectedRating;
      saveSeeds(seeds);

      if (overlayRating) overlayRating.classList.remove("open");
      currentMovie = null;
      selectedRating = 0;
      await showRecommendationsModal();
    });
  }

  // ---------- Avis texte (modal) ----------
  function escapeHtml(value) {
    return String(value ?? "").replace(/[&<>\"']/g, char => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;"
    }[char]));
  }

  if (btnSendOpinion) {
    btnSendOpinion.addEventListener("click", async () => {
      if (!currentMovie) {
        if (opinionResult) opinionResult.textContent = "Aucun film sélectionné.";
        return;
      }
      const texte = opinionText ? opinionText.value.trim() : "";
      if (!texte) {
        if (opinionResult) opinionResult.textContent = "Veuillez écrire un avis.";
        return;
      }
      btnSendOpinion.disabled = true;
      if (opinionResult) opinionResult.textContent = "Analyse…";
      try {
        const result = await agentText(currentMovie.title, texte, currentMovie.id);
        if (result.status === "success") {
          const s = result.summary || {};
          const noteIgnoreeHtml = s.note_ignoree
            ? '<p style="color:#ffb86b;font-size:12px;margin-top:4px;">(note trop basse pour influencer les recommandations)</p>'
            : "";
          if (opinionResult) opinionResult.innerHTML =
            `<p>Film : ${escapeHtml(s.movie || "")} (${s.year ?? ""}) · <strong>Score :</strong> ${s.score === null ? "—" : s.score}/5 · <strong>Sentiment :</strong> ${escapeHtml(s.sentiment || "")}</p>${noteIgnoreeHtml}`;
          // Enregistre dans les seeds seulement si score >= 3.5
          if (s.score !== null && s.score >= 3.5) {
            const seeds = getSeeds();
            seeds[String(currentMovie.id)] = s.score;
            saveSeeds(seeds);
          }
          if (overlayRating) overlayRating.classList.remove("open");
          await showRecommendationsModal(result.recommendations || null);
        } else {
          if (opinionResult) opinionResult.textContent = result.message || "Erreur inconnue.";
        }
      } catch (err) {
        if (opinionResult) opinionResult.textContent = "Erreur lors de l'analyse.";
        console.error(err);
      } finally {
        btnSendOpinion.disabled = false;
      }
    });
  }

  if (overlayRating) overlayRating.addEventListener("click", (e) => {
    if (e.target === overlayRating) overlayRating.classList.remove("open");
  });
  if (overlayReco) overlayReco.addEventListener("click", (e) => {
    if (e.target === overlayReco) overlayReco.classList.remove("open");
  });
  if (closeReco) closeReco.addEventListener("click", () => overlayReco.classList.remove("open"));

  // ---------- Modal recommandations Top-K (via API) ----------
  async function showRecommendationsModal(recs = null) {
    // Si un tableau de recommandations est fourni (ex: depuis la voix), l'affiche directement
    if (Array.isArray(recs)) {
      const films = recs.map(toFilm).filter(Boolean);
      if (recoTitle) recoTitle.textContent = "Recommandations basées sur votre dernier avis";
      if (recoMovie) recoMovie.textContent = films.length > 0 ? films[0].title : "";
      if (recoRating) recoRating.textContent = "";
      if (recoIgnored) recoIgnored.style.display = "none";
      if (!recoGrid) return;
      recoGrid.innerHTML = "";
      if (films.length === 0) {
        recoGrid.innerHTML = "<p style='color:#cecaca;grid-column:1/-1;text-align:center;'>Aucune recommandation trouvée.</p>";
      } else {
        const fragment = document.createDocumentFragment();
        films.forEach((film) => {
          const card = document.createElement("article");
          card.className = "reco-card";
          card.innerHTML = `<img src="${film.image}" alt="${film.title}" loading="lazy" onerror="this.src='images/movie-1.png'"><div class="reco-title">${film.title}</div><div class="reco-rating">${film.rating} / 5 &#9733;</div>`;
          card.style.cursor = "pointer";
          card.addEventListener("click", () => openRatingModal(film));
          fragment.appendChild(card);
        });
        recoGrid.appendChild(fragment);
      }
      if (overlayReco) overlayReco.classList.add("open");
      return;
    }

    // Sinon, lit les seeds et appelle l'API comme avant
    const seeds = Object.entries(getSeeds()).map(([tmdb_id, rating]) => ({
      tmdb_id: parseInt(tmdb_id, 10),
      rating: parseInt(rating, 10),
    }));
    if (seeds.length === 0) {
      alert("Aucune note enregistrée. Notez d'abord au moins un film.");
      return;
    }
    const K = recoKSelect ? parseInt(recoKSelect.value, 10) : 10;
    let data;
    try {
      data = await recommend(seeds, K, true);
    } catch (err) {
      console.warn("recommend failed", err);
      if (recoGrid) recoGrid.innerHTML = "<p style='color:#ffb86b;grid-column:1/-1;text-align:center;'>Erreur lors du chargement des recommandations.</p>";
      if (overlayReco) overlayReco.classList.add("open");
      return;
    }

    const recommendations = data.recommendations || [];
    const ignored = data.ignored || [];
    const films = recommendations.map(toFilm).filter(Boolean);

    if (recoTitle) recoTitle.textContent = "Recommandations basées sur vos notes" + (seeds.length > 1 ? ` (${seeds.length} films)` : "");
    if (recoMovie) recoMovie.textContent = films.length > 0 ? films[0].title : "";
    if (recoRating) recoRating.textContent = "";

    if (recoIgnored) {
      if (ignored && ignored.length > 0) {
        const raisons = ignored.map(i => {
          const reason = i.reason === "rating<3.5" ? "note < 3,5" : i.reason === "not_in_model" ? "hors catalogue modèle" : i.reason;
          return `${i.tmdb_id} (${reason})`;
        }).join(", ");
        recoIgnored.textContent = `Notes ignorées : ${raisons}`;
        recoIgnored.style.display = "block";
      } else {
        recoIgnored.style.display = "none";
      }
    }

    if (!recoGrid) return;
    recoGrid.innerHTML = "";
    if (films.length === 0) {
      recoGrid.innerHTML = "<p style='color:#cecaca;grid-column:1/-1;text-align:center;'>Aucune recommandation trouvée.</p>";
    } else {
      const fragment = document.createDocumentFragment();
      films.forEach((film) => {
        const card = document.createElement("article");
        card.className = "reco-card";
        card.innerHTML = `<img src="${film.image}" alt="${film.title}" loading="lazy" onerror="this.src='images/movie-1.png'"><div class="reco-title">${film.title}</div><div class="reco-rating">${film.rating} / 5 &#9733;</div>`;
        card.style.cursor = "pointer";
        card.addEventListener("click", () => openRatingModal(film));
        fragment.appendChild(card);
      });
      recoGrid.appendChild(fragment);
    }
    if (overlayReco) overlayReco.classList.add("open");
  }

  // Expose pour voice.js
  window.FilmLane = {
    openRatingModal,
    renderRecommendations: showRecommendationsModal,
  };

  // ---------- Clic sur le film de la page movie-detail.html ----------
  const detailImg = document.querySelector(".movie-detail .img img");
  if (detailImg) {
    detailImg.style.cursor = "pointer";
    detailImg.addEventListener("click", async (e) => {
      e.preventDefault();
      e.stopPropagation();
      const titleEl = document.querySelector(".movie-detail .content h4");
      if (titleEl) {
        try {
          const results = await searchMovies(titleEl.textContent.trim());
          const film = results.map(toFilm)[0];
          if (film) openRatingModal(film);
        } catch (err) {
          console.warn("searchMovies (detail) failed", err);
        }
      }
    });
  }

  // ---------- Intercepter les clics sur les liens movie-detail.html (sections statiques) ----------
  document.addEventListener("click", async function(e) {
    const link = e.target.closest('a[href="movie-detail.html"]');
    if (!link) return;
    e.preventDefault();
    e.stopPropagation();

    const card = link.closest(".card") || link.closest(".movie-card") || link.closest("li");
    let film = null;
    if (card) {
      const titleEl = card.querySelector("h4");
      if (titleEl) {
        try {
          const results = await searchMovies(titleEl.textContent.trim());
          const found = results.map(toFilm)[0];
          if (found) film = found;
        } catch (err) {
          console.warn("searchMovies (link) failed", err);
        }
      }
    }
    if (film) openRatingModal(film);
  }, true);

  // ---------- Initialisation : grille d'accueil avec films populaires ----------
  (async () => {
    try {
      const popular = await popularMovies();
      renderMovies(popular.map(toFilm));
    } catch (err) {
      console.warn("popularMovies (init) failed", err);
      renderMovies([]);
    }
  })();

  setupStars();
});
