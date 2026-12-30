"""FastAPI application for PayApp Auditor."""
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .config import VERSION
from .auth import router as auth_router
from .routes import router as domain_router
from .db import check_db, init_db
from .ratelimit import RateLimitMiddleware


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(title="PayApp Auditor", version=VERSION, lifespan=lifespan)

app.add_middleware(RateLimitMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/health")
@app.get("/health", include_in_schema=False)
def health() -> dict:
    db_ok = False
    try:
        db_ok = check_db()
    except Exception:
        db_ok = False
    return {
        "status": "ok" if db_ok else "degraded",
        "db": "ok" if db_ok else "error",
        "version": VERSION,
    }


app.include_router(auth_router)
app.include_router(domain_router)

# Serve the built SPA (frontend/dist) from the same origin as the API, so the
# app runs as a single process on $PORT (preview ship serves /api/health and
# the UI from one server). The mount must come last so /api/* wins, and it
# falls back to index.html for SPA paths like /share/<token>.
SPA_DIST = Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"


class SPAStaticFiles(StaticFiles):
    async def get_response(self, path: str, scope):
        try:
            return await super().get_response(path, scope)
        except Exception:  # unknown SPA path -> index.html for client routing
            return await super().get_response("index.html", scope)


if SPA_DIST.is_dir():
    app.mount("/", SPAStaticFiles(directory=SPA_DIST, html=True), name="spa")