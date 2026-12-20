"""
backend/routers/favorites.py

POST /api/favorites/{recipe_id}  — add a recipe to the current user's favorites
GET  /api/favorites              — list the current user's favorites

RLS enforces:
  favorites_self_insert: user_id = app.user_id AND recipe EXISTS
  favorites_self_read:   user_id = app.user_id
  (culinary_member and culinary_creator only — guests cannot access favorites)
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from backend.db import get_db, DbCtx
from backend.models import FavoriteItem, FavoritesResponse

router = APIRouter(prefix="/api/favorites", tags=["favorites"])

_ALLOWED_ROLES = {"member", "creator", "admin"}


def _require_authenticated(role: str, user_id: str) -> None:
    if role not in _ALLOWED_ROLES:
        raise HTTPException(status_code=403, detail="Favorites require member, creator, or admin role")
    if not user_id:
        raise HTTPException(status_code=401, detail="X-User-Id header required")


# ── POST /api/favorites/{recipe_id} ──────────────────────────────────────────

@router.post("/{recipe_id}", response_model=FavoriteItem, status_code=201)
async def add_favorite(
    recipe_id: int,
    db_ctx: Annotated[DbCtx, Depends(get_db)],
):
    conn, role, user_id = db_ctx
    _require_authenticated(role, user_id)

    try:
        cur = await conn.execute(
            """
            INSERT INTO user_favorites (user_id, recipe_id)
            VALUES (%s, %s)
            ON CONFLICT DO NOTHING
            """,
            [int(user_id), recipe_id],
        )
        # Fetch the row whether inserted fresh or already existed
        cur2 = await conn.execute(
            "SELECT user_id, recipe_id, saved_at FROM user_favorites "
            "WHERE user_id = %s AND recipe_id = %s",
            [int(user_id), recipe_id],
        )
        row = await cur2.fetchone()
    except Exception as exc:
        raise HTTPException(status_code=404, detail="Recipe not found or not accessible") from exc

    if not row:
        raise HTTPException(status_code=404, detail="Recipe not found or not accessible")
    return row


# ── GET /api/favorites ────────────────────────────────────────────────────────

@router.get("/", response_model=FavoritesResponse)
async def list_favorites(
    db_ctx: Annotated[DbCtx, Depends(get_db)],
    limit: int = 20,
    offset: int = 0,
):
    conn, role, user_id = db_ctx
    _require_authenticated(role, user_id)

    cur = await conn.execute(
        "SELECT user_id, recipe_id, saved_at FROM user_favorites "
        "ORDER BY saved_at DESC LIMIT %s OFFSET %s",
        [limit, offset],
    )
    items = await cur.fetchall()

    cur2 = await conn.execute(
        "SELECT COUNT(*) AS n FROM user_favorites"
    )
    total_row = await cur2.fetchone()
    total = total_row["n"] if total_row else 0

    return {"items": items, "total": total}
