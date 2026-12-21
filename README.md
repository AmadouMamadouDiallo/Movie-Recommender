<div align="center">

# 🎬 FilmLane

### Système de recommandation de films par deep learning, avec agent conversationnel et recherche vocale

*Architecture Two-Tower + reranker SetRank · Agent LangGraph · Transcription Whisper · API FastAPI*

![Python](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)
![PyTorch](https://img.shields.io/badge/PyTorch-Deep%20Learning-EE4C2C?logo=pytorch&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-API-009688?logo=fastapi&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-Agent-1C3C3C)
![Ollama](https://img.shields.io/badge/Ollama-LLM%20local-000000)
![Whisper](https://img.shields.io/badge/faster--whisper-Voix-74aa9c)
![Licence](https://img.shields.io/badge/Licence-GPL--3.0-blue)

</div>

---

## 📌 En bref

**FilmLane** recommande des films à partir de ceux que vous avez aimés. Vous notez quelques films (à la souris, par écrit ou **à la voix**), et le modèle vous propose une sélection personnalisée.

Le moteur de recommandation est un réseau de neurones **Two-Tower** entraîné sur le catalogue Netflix jusqu'en 2017, complété par un **reranker SetRank** qui affine le classement final. Un **agent LLM local** (Ollama) comprend vos avis rédigés en langage naturel, et **Whisper** transcrit vos avis vocaux en temps réel.

---

## ✨ Fonctionnalités

- 🎯 **Recommandations personnalisées** à partir de quelques films notés
- 🧠 **Two-Tower + SetRank** : sélection rapide de 100 candidats, puis reranking précis du Top 10
- 💬 **Avis en langage naturel** : l'agent comprend « J'ai adoré Interstellar, mais Inception m'a moins plu »
- 🎙️ **Recherche et avis vocaux** : transcription en streaming via WebSocket (faster-whisper)
- 🔤 **Recherche tolérante aux fautes** : correspondance floue et phonétique des titres (rapidfuzz, metaphone)
- 🖥️ **Interface web complète** servie directement par l'API (catalogue, fiches films, affiches)
- 📖 **Documentation interactive** de l'API (Swagger) sur `/docs`

---

## 🏗️ Architecture du modèle

<img width="1416" height="1087" alt="Architecture" src="https://github.com/user-attachments/assets/7b275013-5826-443c-a4ca-ebb7700f8a9b" />

**Étape 1 : Two-Tower (retrieval).** Une tour encode les films (genres, mots-clés, langue, année, embeddings sémantiques du résumé), l'autre encode l'utilisateur à partir des films qu'il a notés. On calcule un vecteur utilisateur, puis on compare par **similarité cosinus** avec tout le catalogue pour récupérer les 100 meilleurs candidats.

**Étape 2 : SetRank (reranking).** Le reranker observe l'ensemble des 100 candidats en même temps et produit le Top 10 final. Cela permet de **contourner le biais de position** de la première étape.

---

## 📈 Performances

**Sans reranking**

<img width="3300" height="900" alt="Courbes d'entraînement" src="https://github.com/user-attachments/assets/e9bb56b7-bca0-4766-b4b5-abea0ca88a44" />

**Avec reranking**

<img width="2475" height="600" alt="Courbes d'entraînement avec reranking" src="https://github.com/user-attachments/assets/f2fc3d75-9552-42c3-b1af-33c5bfc8b287" />

**Apport du reranking**

<img width="1650" height="630" alt="Comparaison avec et sans reranker" src="https://github.com/user-attachments/assets/1df1e18d-0a4c-4e0e-8913-c034cd276a39" />

---

## 🧰 Stack technique

| Couche | Technologie |
|---|---|
| Modèle de recommandation | PyTorch (Two-Tower + SetRank) |
| API | FastAPI + Uvicorn |
| Agent texte | LangGraph + Ollama (`langchain-ollama`) |
| Voix | faster-whisper (transcription en streaming) |
| Recherche de titres | rapidfuzz, metaphone |
| Données | pandas, SQLite |
| Frontend | HTML / CSS / JavaScript |
| Tests | pytest, httpx |

---

## 🚀 Démarrage rapide

> L'API sert à la fois l'API REST **et** le site web. Ouvrir `index.html` directement ne suffit pas : il faut lancer le serveur.

```bash
# 1. Installer les dépendances
pip install -r requirements.txt

# 2. Lancer Ollama (dans un terminal séparé)
ollama serve
ollama pull mistral        # ou un autre modèle (voir `ollama list`)

# 3. Configurer l'environnement
cp .env.example .env

# 4. Lancer le backend
cd FILMLANE
uvicorn backend.main:app --reload
```

Ouvrez ensuite **http://localhost:8000** dans votre navigateur.
La documentation interactive de l'API est sur **http://localhost:8000/docs**.

### Variables d'environnement

| Variable | Rôle | Défaut |
|---|---|---|
| `OLLAMA_MODEL` | Modèle Ollama utilisé par l'agent | `mistral` |
| `OLLAMA_BASE_URL` | Adresse du serveur Ollama | `http://localhost:11434` |
| `WHISPER_MODEL` | Taille du modèle Whisper | `small` |
| `WHISPER_DEVICE` | `cpu` ou `cuda` | `cpu` |
| `WHISPER_COMPUTE_TYPE` | Précision de calcul | `int8` |
| `POSTER_SOURCE` | `local` (images du dépôt) ou `tmdb` | `local` |
| `POSTER_MODE` | `stable` ou `random` | `stable` |

### Fichiers nécessaires

| Fichier | Chemin | Remarque |
|---|---|---|
| Modèle entraîné | `FILMLANE/backend/model/artifacts/two_tower_setrank_bundle.pt` | Fourni dans le dépôt |
| Catalogue des films | `FILMLANE/backend/data/movies.csv` | Fourni ; sinon `python training/prepare_catalog.py` |

---

## 🔌 Routes de l'API

| Méthode | Route | Description |
|---|---|---|
| `GET` | `/api/movies/search?q=...` | Recherche de films |
| `GET` | `/api/movies/popular` | Films populaires |
| `POST` | `/api/recommend` | Recommandations à partir de films notés `{tmdb_id, rating}` |
| `POST` | `/api/agent/text` | Avis rédigé, interprété par l'agent |
| `POST` | `/api/confirm` | Confirmation d'un film (parcours vocal) |
| `WS` | `/ws/transcribe` | Transcription audio en streaming |

---

## 🏋️ Entraîner votre propre modèle

Le dossier `training/` contient tout le pipeline :

```bash
python training/prepare_catalog.py     # prépare le catalogue de films
python training/train_two_tower.py     # entraîne Two-Tower puis SetRank
```

Vous pouvez entraîner un modèle de zéro ou affiner (fine-tune) le modèle fourni sur un autre jeu de données.
Dataset utilisé : [The Movies Dataset (Kaggle)](https://www.kaggle.com/datasets/rounakbanik/the-movies-dataset).

---

## 🧪 Tests

```bash
cd FILMLANE
pytest ../tests/
```

Les tests de bout en bout nécessitent que l'API soit lancée et, pour le test de l'agent, qu'Ollama soit accessible.

---

## 📁 Structure du projet

```text
Movie-Recommender/
├── FILMLANE/
│   ├── backend/
│   │   ├── agent/          # Agent LangGraph (prompts, schémas)
│   │   ├── api/            # Routes FastAPI (films, recommandations, voix)
│   │   ├── model/          # Architecture et moteur d'inférence
│   │   ├── services/       # Service de recommandation, résumé des avis
│   │   ├── tools/          # Recherche floue et phonétique des titres
│   │   ├── database/       # SQLite
│   │   └── main.py
│   └── frontend/           # Site web (HTML, CSS, JS, affiches)
├── training/               # Préparation des données et entraînement
├── tests/                  # Tests de bout en bout, voix, affiches
├── requirements.txt
└── .env.example
```

---

## 📄 Licence

Distribué sous licence **GNU GPL v3**. Voir le fichier [`LICENSE`](LICENSE).

---

<div align="center">

Réalisé par **Amadou Diallo**

</div>
