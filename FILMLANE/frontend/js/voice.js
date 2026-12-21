const startButton = document.getElementById("voice-start");
const stopButton = document.getElementById("voice-stop");
const statusElement = document.getElementById("voice-status");
const transcriptElement = document.getElementById("voice-transcript");
const analysisSection = document.getElementById("voice-panel");
const extractedElement = document.getElementById("voice-candidates");
const candidatesElement = document.getElementById("voice-candidates");
const voiceSummaryElement = document.getElementById("voice-summary");
const finalResultElement = document.getElementById("voice-candidates");

let socket = null;
let mediaStream = null;
let audioContext = null;
let processor = null;
let source = null;
let isStopping = false;
let currentVoiceResult = null;

function setStatus(message) {
  statusElement.textContent = message;
}

function downsampleTo16k(input, inputRate) {
  const outputRate = 16000;
  const ratio = inputRate / outputRate;
  const outputLength = Math.floor(input.length / ratio);
  const output = new Int16Array(outputLength);

  for (let i = 0; i < outputLength; i++) {
    const start = Math.floor(i * ratio);
    const end = Math.min(Math.floor((i + 1) * ratio), input.length);
    let sum = 0;
    for (let j = start; j < end; j++) sum += input[j];
    const sample = Math.max(-1, Math.min(1, sum / Math.max(1, end - start)));
    output[i] = sample < 0 ? sample * 0x8000 : sample * 0x7fff;
  }
  return output;
}

async function startRecording() {
  try {
    startButton.disabled = true;
    analysisSection.classList.add("hidden");
    candidatesElement.innerHTML = "";
    finalResultElement.innerHTML = "";
    if (voiceSummaryElement) voiceSummaryElement.innerHTML = "";
    if (voiceSummaryElement) voiceSummaryElement.style.display = "none";
    currentVoiceResult = null;
    setStatus("Demande d'accès au microphone…");

    mediaStream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1,
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true
      }
    });

    const protocol = location.protocol === "https:" ? "wss:" : "ws:";
    socket = new WebSocket(`${protocol}//${location.host}/ws/transcribe`);
    socket.binaryType = "arraybuffer";

    socket.onmessage = async (event) => {
      const message = JSON.parse(event.data);

      if (message.type === "transcript") {
        transcriptElement.textContent = message.text || "Je n'ai pas encore reconnu de parole…";
        if (message.final) setStatus("Transcription terminée. Analyse par l'IA…");
      }

      if (message.type === "voice_result") {
        currentVoiceResult = message.result;
        displayVoiceResult(currentVoiceResult);
      }

      if (message.type === "error") {
        setStatus(`Erreur : ${message.message}`);
        cleanupAudio();
        stopButton.disabled = true;
        startButton.disabled = false;
      }
    };

    socket.onerror = () => {
      setStatus("Erreur de connexion WebSocket.");
      cleanupAudio();
      stopButton.disabled = true;
      startButton.disabled = false;
    };

    socket.onclose = () => {
      cleanupAudio();
      stopButton.disabled = true;
      startButton.disabled = false;
      if (!currentVoiceResult) setStatus("Connexion terminée.");
    };

    await new Promise((resolve, reject) => {
      socket.onopen = resolve;
      socket.addEventListener("error", reject, { once: true });
    });

    audioContext = new AudioContext();
    source = audioContext.createMediaStreamSource(mediaStream);
    processor = audioContext.createScriptProcessor(4096, 1, 1);

    processor.onaudioprocess = (event) => {
      if (!socket || socket.readyState !== WebSocket.OPEN || isStopping) return;
      const input = event.inputBuffer.getChannelData(0);
      const pcm = downsampleTo16k(input, audioContext.sampleRate);
      if (pcm.length) socket.send(pcm.buffer);
      event.outputBuffer.getChannelData(0).fill(0);
    };

    source.connect(processor);
    processor.connect(audioContext.destination);

    transcriptElement.textContent = "";
    isStopping = false;
    stopButton.disabled = false;
    setStatus("Micro actif – parle maintenant.");
  } catch (error) {
    setStatus(`Impossible d'activer le microphone : ${error.message}`);
    cleanupAudio();
    startButton.disabled = false;
    stopButton.disabled = true;
  }
}

function cleanupAudio() {
  if (processor) {
    processor.disconnect();
    processor.onaudioprocess = null;
    processor = null;
  }
  if (source) {
    source.disconnect();
    source = null;
  }
  if (audioContext) {
    audioContext.close().catch(() => {});
    audioContext = null;
  }
  if (mediaStream) {
    mediaStream.getTracks().forEach(track => track.stop());
    mediaStream = null;
  }
}

function stopRecording() {
  if (!socket || socket.readyState !== WebSocket.OPEN) return;
  isStopping = true;
  stopButton.disabled = true;
  setStatus("Finalisation de la transcription puis analyse par l'IA…");
  cleanupAudio();
  socket.send(JSON.stringify({ type: "stop" }));
}

function displayVoiceResult(result) {
  analysisSection.classList.remove("hidden");
  extractedElement.innerHTML = `
    <p><strong>Titre identifié :</strong> ${escapeHtml(result.movie_title || result.title_mention || "Non identifié")}</p>
    <p><strong>Opinion extraite :</strong> ${escapeHtml(result.opinion || "Non identifiée")}</p>
    <p class="muted">Confiance déclarée par l'IA : ${result.confidence ?? "—"}</p>
  `;

  if (result.status === "selection_required") {
    setStatus("Film(s) trouvé(s) : confirme celui dont tu parlais.");
    candidatesElement.innerHTML = "<h4>Quel film voulais-tu noter ?</h4>";

    // Auto-confirmer s'il n'y a qu'un seul candidat
    if (result.candidates.length === 1) {
      confirmMovie(result.candidates[0].tmdb_id);
      return;
    }

    result.candidates.forEach((movie) => {
      const card = document.createElement("div");
      card.className = "candidate";
      const title = document.createElement("strong");
      title.textContent = `${movie.title} (${movie.release_year ?? "année inconnue"})`;
      const meta = document.createElement("p");
      meta.className = "muted";
      meta.textContent = `Similarité : ${movie.similarity}% · TMDB : ${movie.tmdb_id}`;
      const button = document.createElement("button");
      button.textContent = "Confirmer ce film";
      button.addEventListener("click", () => confirmMovie(movie.tmdb_id));
      card.append(title, meta, button);
      candidatesElement.appendChild(card);
    });
  } else {
    candidatesElement.textContent = result.message || "Le film n'a pas pu être identifié.";
    setStatus(result.status === "movie_not_found" ? "Film introuvable." : "Une précision est nécessaire.");
  }
}

async function confirmMovie(tmdbId) {
  if (!currentVoiceResult) return;

  const movieTitle = currentVoiceResult.search_query
    || currentVoiceResult.movie_title
    || currentVoiceResult.title_mention;

  setStatus("Confirmation du film et attribution de la note…");
  candidatesElement.querySelectorAll("button").forEach(button => button.disabled = true);

  try {
    const response = await fetch("/api/confirm", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        movie_title: movieTitle,
        opinion: currentVoiceResult.opinion,
        selected_tmdb_id: tmdbId
      })
    });

    const result = await response.json();

    if (!response.ok || result.status !== "success") {
      throw new Error(result.message || JSON.stringify(result));
    }

    const feedback = result.feedback;

    // Résumé vocal dans le panneau dédié
    if (result.summary) {
      const s = result.summary;
      const noteIgnoree = s.note_ignoree
        ? " <span style=\"color:#ffb86b;font-size:12px;\">(note trop basse pour influencer les recommandations)</span>"
        : "";
      voiceSummaryElement.innerHTML = `
        <p><strong>Vous avez dit :</strong> « ${escapeHtml(s.opinion || "")} »</p>
        <p><strong>Film :</strong> ${escapeHtml(s.movie || "")} (${s.year ?? ""}) · <strong>Score :</strong> ${s.score === null ? "—" : s.score}/5 · <strong>Sentiment :</strong> ${escapeHtml(s.sentiment || "")}${noteIgnoree}</p>
      `;
      voiceSummaryElement.style.display = "block";
    }

    finalResultElement.innerHTML = `
      <p class="success">Avis enregistré dans le résultat de traitement !</p>
      <h3>${escapeHtml(feedback.movie_title)} — ${feedback.release_year ?? ""}</h3>
      <p><strong>Note :</strong> ${feedback.evaluation.rating}/5</p>
      <p><strong>Sentiment :</strong> ${escapeHtml(feedback.evaluation.sentiment)}</p>
      <p><strong>Avis :</strong> ${escapeHtml(feedback.opinion)}</p>
    `;
    setStatus("Film confirmé et note calculée.");

    // Recommandations mises à jour après la nouvelle note
    if (result.recommendations && window.FilmLane && window.FilmLane.renderRecommendations) {
      window.FilmLane.renderRecommendations(result.recommendations);
    }
  } catch (error) {
    setStatus(`Erreur lors de la confirmation : ${error.message}`);
    candidatesElement.querySelectorAll("button").forEach(button => button.disabled = false);
  }
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, char => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;"
  }[char]));
}

if (startButton) startButton.addEventListener("click", startRecording);
if (stopButton) stopButton.addEventListener("click", stopRecording);

const btnVoiceAvis = document.getElementById("btn-voice-avis");
const voiceClose = document.getElementById("voice-close");
const voicePanel = document.getElementById("voice-panel");

if (btnVoiceAvis) {
  btnVoiceAvis.addEventListener("click", () => {
    if (voicePanel) voicePanel.style.display = "block";
    startRecording();
  });
}
if (voiceClose && voicePanel) {
  voiceClose.addEventListener("click", () => {
    voicePanel.style.display = "none";
  });
}
