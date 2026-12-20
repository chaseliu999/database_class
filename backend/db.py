"""
backend/db.py

Connection pool (psycopg3 async) + per-request FastAPI dependency.

Design
------
• Superuser (liumin) pool — can SET LOCAL ROLE to downgrade per-request.
• Every request runs inside a single explicit transaction:
    BEGIN
    SET LOCAL ROLE  culinary_{guest|member|creator|admin}
    SET LOCAL app.user_id = '<uid>'
    … route handler SQL …
    COMMIT  (or ROLLBACK on exception)
  SET LOCAL reverts automatically at transaction end, so the connection
  returns to the pool as 'liumin' with no leaked state.
• Yields (conn, role, user_id) so routes know which columns they may select.
"""

from __future__ import annotations

import os
from typing import AsyncGenerator

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from fastapi import HTTPException, Request

# ── DSN ───────────────────────────────────────────────────────────────────────
DSN = (
    f"host={os.getenv('PGHOST', 'localhost')} "
    f"port={os.getenv('PGPORT', '5432')} "
    f"dbname={os.getenv('PGDATABASE', 'culinary')} "
    f"user={os.getenv('PGUSER', 'liumin')} "
    f"password={os.getenv('PGPASSWORD', '')}"
)

ROLE_MAP: dict[str, str] = {
    "guest":   "culinary_guest",
    "member":  "culinary_member",
    "creator": "culinary_creator",
    "admin":   "culinary_admin",
}

# AGE DSN — same DB; psycopg2 used for AGE because LOAD 'age' is session-level
AGE_DSN = dict(
    host=os.getenv("PGHOST",     "localhost"),
    port=int(os.getenv("PGPORT", "5432")),
    dbname=os.getenv("PGDATABASE", "culinary"),
    user=os.getenv("PGUSER",     "liumin"),
    password=os.getenv("PGPASSWORD", ""),
)

# ── Pool ──────────────────────────────────────────────────────────────────────
async def _configure(conn: psycopg.AsyncConnection) -> None:
    """Called once per new pool connection — set row_factory and autocommit."""
    conn.row_factory = dict_row
    # Keep autocommit=False; we'll manage transactions explicitly.


pool: AsyncConnectionPool | None = None


async def open_pool() -> None:
    global pool
    pool = AsyncConnectionPool(
        conninfo=DSN,
        min_size=2,
        max_size=10,
        open=False,
        configure=_configure,
    )
    await pool.open()


async def close_pool() -> None:
    if pool:
        await pool.close()


# ── Per-request dependency ────────────────────────────────────────────────────
DbCtx = tuple[psycopg.AsyncConnection, str, str]  # (conn, role, user_id)


async def get_db(request: Request) -> AsyncGenerator[DbCtx, None]:
    """
    FastAPI dependency.  Yields (conn, role, user_id).

    Headers consumed:
        X-Role    : guest | member | creator | admin  (default: guest)
        X-User-Id : numeric user_id  (required for member / creator; ignored for guest)
    """
    role = request.headers.get("X-Role", "guest").lower()
    user_id = request.headers.get("X-User-Id", "")

    if role not in ROLE_MAP:
        role = "guest"
    if user_id and not user_id.isdigit():
        raise HTTPException(status_code=400, detail="X-User-Id must be a positive integer")
    if role in ("member", "creator") and not user_id:
        raise HTTPException(status_code=401, detail=f"X-User-Id header required for role '{role}'")

    pg_role = ROLE_MAP[role]

    async with pool.connection() as conn:  # type: ignore[union-attr]
        async with conn.transaction():
            await conn.execute(f"SET LOCAL ROLE {pg_role}")
            # set_config(..., true) == SET LOCAL — reverts at txn end
            await conn.execute(
                "SELECT set_config('app.user_id', %s, true)", [user_id]
            )
            yield conn, role, user_id
        # transaction committed/rolled back; role and user_id reset automatically
