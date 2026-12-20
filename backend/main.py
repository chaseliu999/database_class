"""
backend/main.py

FastAPI application entry point.

Run:
    uvicorn backend.main:app --reload --port 8000

Auth model (header-based, simplified for demo):
    X-Role    : guest | member | creator | admin
    X-User-Id : numeric user_id  (required for member / creator)

Every request runs inside a single PostgreSQL transaction with
SET LOCAL ROLE + SET LOCAL app.user_id so all RLS policies are enforced.
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI

from backend import db as _db
from backend.routers import favorites, ingredients, recipes


@asynccontextmanager
async def lifespan(app: FastAPI):
    await _db.open_pool()
    yield
    await _db.close_pool()


app = FastAPI(
    title="Culinary Recipe API",
    description=(
        "Smart Culinary Recipe & Diet Recommendation System. "
        "Backed by PostgreSQL 18 with RLS, pgvector HNSW, and Apache AGE."
    ),
    version="1.0.0",
    lifespan=lifespan,
)

app.include_router(recipes.router)
app.include_router(ingredients.router)
app.include_router(favorites.router)


@app.get("/health")
async def health():
    return {"status": "ok"}
