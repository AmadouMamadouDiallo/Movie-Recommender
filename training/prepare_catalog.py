
from pathlib import Path
import pandas as pd
import ast
import re

# ==========================================
# 1. PATHS
# ==========================================

BASE_DIR = Path(__file__).resolve().parent

INPUT_PATH = BASE_DIR / "data" / "raw" / "movies_metadata.csv"
OUTPUT_PATH = BASE_DIR / "data" / "movies.csv"

# ==========================================
# 2. LOAD DATA
# ==========================================

print("Chargement du catalogue...")

df = pd.read_csv(INPUT_PATH, low_memory=False)

print("Dimensions initiales :", df.shape)

# ==========================================
# 3. SELECT USEFUL COLUMNS
# ==========================================

columns = [
    "id",
    "imdb_id",
    "title",
    "original_title",
    "release_date",
    "genres",
    "overview",
    "original_language",
    "poster_path"
]

df = df[columns].copy()

# ==========================================
# 4. CLEAN TEXT
# ==========================================

for column in ["title", "original_title", "overview"]:
    df[column] = df[column].fillna("").astype(str).str.strip()

# Remove films without a title
df = df[df["title"] != ""].copy()

# ==========================================
# 5. CLEAN TMDB ID
# ==========================================

df["id"] = pd.to_numeric(df["id"], errors="coerce")

# Remove invalid TMDB identifiers
df = df.dropna(subset=["id"]).copy()

# Convert valid IDs to integers
df["tmdb_id"] = df["id"].astype("int64")

# ==========================================
# 6. CLEAN IMDB ID
# ==========================================

df["imdb_id"] = df["imdb_id"].fillna("").astype(str).str.strip()

# Keep only valid IMDb identifiers
df.loc[
    ~df["imdb_id"].str.match(r"^tt\d+$"),
    "imdb_id"
] = ""

# ==========================================
# 7. EXTRACT RELEASE YEAR
# ==========================================

df["release_date"] = pd.to_datetime(
    df["release_date"],
    errors="coerce"
)

df["release_year"] = df["release_date"].dt.year

# ==========================================
# 8. EXTRACT GENRES
# ==========================================

def extract_genres(value):

    if pd.isna(value):
        return ""

    try:
        genres = ast.literal_eval(value)

        if isinstance(genres, list):
            names = [
                genre["name"]
                for genre in genres
                if isinstance(genre, dict) and "name" in genre
            ]

            return ", ".join(names)

    except (ValueError, SyntaxError, TypeError):
        pass

    return ""


df["genres"] = df["genres"].apply(extract_genres)

# ==========================================
# 9. FINAL CATALOG
# ==========================================

catalog = df.rename(
    columns={
        "title": "title",
        "original_title": "original_title",
        "overview": "overview",
        "original_language": "original_language",
        "poster_path": "poster_path"
    }
)

catalog = catalog[
    [
        "tmdb_id",
        "imdb_id",
        "title",
        "original_title",
        "release_year",
        "genres",
        "overview",
        "original_language",
        "poster_path"
    ]
].copy()

# Remove duplicate TMDB IDs
catalog = catalog.drop_duplicates(
    subset=["tmdb_id"],
    keep="first"
)

# ==========================================
# 10. SAVE
# ==========================================

OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)

catalog.to_csv(
    OUTPUT_PATH,
    index=False,
    encoding="utf-8"
)

# ==========================================
# 11. REPORT
# ==========================================

print("\n" + "=" * 55)
print("CATALOGUE FILMLANE")
print("=" * 55)

print("Nombre de films :", len(catalog))
print("TMDB IDs manquants :", catalog["tmdb_id"].isna().sum())
print("IMDb IDs manquants :", (catalog["imdb_id"] == "").sum())
print("Titres manquants :", (catalog["title"] == "").sum())
print("Doublons TMDB :", catalog["tmdb_id"].duplicated().sum())

print("\nAperçu :")
print(catalog.head(10).to_string(index=False))

print("\nFichier créé :", OUTPUT_PATH)
