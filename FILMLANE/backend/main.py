import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from backend.config import FRONTEND_DIR
from backend.database.database import init_db
from backend.model.engine import get_engine

from backend.api import movies, recommend, voice


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    await asyncio.to_thread(get_engine)
    yield


app = FastAPI(title="FilmLane API", lifespan=lifespan)

app.include_router(movies.router)
app.include_router(recommend.router)
app.include_router(voice.router)

app.mount(
    "/",
    StaticFiles(directory=str(FRONTEND_DIR), html=True),
    name="frontend",
)