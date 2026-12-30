"""FastAPI application for PayApp Auditor."""
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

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