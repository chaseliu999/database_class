"""
tests/conftest.py

Session-scoped fixtures:
  • Ensure test users (member id=99998, admin id=99999) exist.
  • Provide a starlette TestClient wired to the FastAPI app.
"""

import os
import psycopg2
import pytest
from fastapi.testclient import TestClient

from backend.main import app

# ── Seed test users ───────────────────────────────────────────────────────────

@pytest.fixture(scope="session", autouse=True)
def seed_test_users():
    """Create member (99998) and admin (99999) users if they don't exist.
    Runs as superuser (PGUSER) which bypasses RLS."""
    conn = psycopg2.connect(
        host=os.getenv("PGHOST", "localhost"),
        port=int(os.getenv("PGPORT", "5432")),
        dbname=os.getenv("PGDATABASE", "culinary"),
        user=os.getenv("PGUSER", "postgres"),
        password=os.getenv("PGPASSWORD", ""),
    )
    with conn.cursor() as cur:
        cur.execute("""
            INSERT INTO users (user_id, display_name, role)
            VALUES (99998, 'test_member', 'member'),
                   (99999, 'test_admin',  'admin')
            ON CONFLICT (user_id) DO UPDATE
              SET display_name = EXCLUDED.display_name,
                  role         = EXCLUDED.role
        """)
    conn.commit()
    conn.close()


# ── App client ────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def client():
    """TestClient triggers the FastAPI lifespan (pool open/close)."""
    with TestClient(app) as c:
        yield c


# ── Helpers ───────────────────────────────────────────────────────────────────

def guest_headers():
    return {"X-Role": "guest"}

def member_headers(uid: int = 99998):
    return {"X-Role": "member", "X-User-Id": str(uid)}

def creator_headers(uid: int = 1):
    return {"X-Role": "creator", "X-User-Id": str(uid)}

def admin_headers(uid: int = 99999):
    return {"X-Role": "admin", "X-User-Id": str(uid)}
