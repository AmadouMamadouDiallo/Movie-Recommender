from pathlib import Path
import os
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

BACKEND_DIR = Path(__file__).resolve().parent
DATA_DIR = BACKEND_DIR / "data"
CATALOG_PATH = DATA_DIR / "movies.csv"
DB_PATH = DATA_DIR / "filmlane.db"
BUNDLE_PATH = BACKEND_DIR / "model" / "artifacts" / "two_tower_setrank_bundle.pt"
FRONTEND_DIR = BACKEND_DIR.parent / "frontend"
MIN_SEED_RATING = 3.5

# Variables d'environnement
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "mistral")
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
WHISPER_MODEL = os.getenv("WHISPER_MODEL", "small")
WHISPER_DEVICE = os.getenv("WHISPER_DEVICE", "cpu")
WHISPER_COMPUTE_TYPE = os.getenv("WHISPER_COMPUTE_TYPE", "int8")

# --- Posters ---
POSTER_SOURCE = os.getenv("POSTER_SOURCE", "local")   # "local" | "tmdb"
POSTER_MODE   = os.getenv("POSTER_MODE", "stable")    # "stable" | "random"
POSTERS_DIR   = FRONTEND_DIR / "images"