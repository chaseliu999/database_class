"""
backend/routers/ingredients.py

GET /api/ingredients/{name}/substitutes

Queries the Apache AGE culinary_graph (native PG18) using Cypher via psycopg2.
Two relationship types are returned:
  • CO_OCCURS      — ingredients that frequently appear together (weight = shared recipe count)
  • SUBSTITUTES_FOR — ingredients sharing the same base word (Jaccard similarity score)

LOAD 'age' is session-level, so we open a fresh psycopg2 connection per request
and close it immediately after — no pooling needed for AGE.
"""

from __future__ import annotations

import asyncio
import os

from fastapi import APIRouter

from backend.models import CoOccurrence, Substitute, SubstitutesResponse

router = APIRouter(prefix="/api/ingredients", tags=["ingredients"])

GRAPH = "culinary_graph"

_AGE_DSN = dict(
    host=os.getenv("PGHOST",     "localhost"),
    port=int(os.getenv("PGPORT", "5432")),
    dbname=os.getenv("PGDATABASE", "culinary"),
    user=os.getenv("PGUSER",     "liumin"),
    password=os.getenv("PGPASSWORD", ""),
)


def _query_age_sync(name: str, limit: int) -> dict:
    """Run both CO_OCCURS and SUBSTITUTES_FOR Cypher queries synchronously.

    A fresh psycopg2 connection is opened for every call because LOAD 'age' is
    session-scoped in PostgreSQL. Sharing an AGE connection with the main async
    pool would require loading the extension on every pooled connection, which
    is fragile. The overhead of one extra connection per graph request is
    acceptable given how infrequently these queries run.
    """
    import psycopg2

    conn = psycopg2.connect(**_AGE_DSN)
    conn.autocommit = True
    results: dict = {"co_occurs": [], "substitutes": []}

    try:
        with conn.cursor() as cur:
            cur.execute("LOAD 'age'")
            cur.execute("SET search_path = ag_catalog, public")

            # AGE's cypher() function does not support standard psycopg2
            # parameterized queries (%s) inside the Cypher string itself.
            # Values must be interpolated as literals. Single quotes in the
            # ingredient name are escaped manually to prevent syntax errors.
            # (A production system would need stricter sanitization here.)
            safe = name.replace("'", "\\'")

            # CO_OCCURS: undirected match — AGE stores edges as directed but
            # the dash-dash pattern (-[r]-) matches in either direction.
            cur.execute(f"""
                SELECT * FROM cypher('{GRAPH}', $$
                    MATCH (a:Ingredient {{name: '{safe}'}})-[r:CO_OCCURS]-(b:Ingredient)
                    RETURN b.name AS ingredient, r.weight AS shared_recipes
                    ORDER BY r.weight DESC LIMIT {int(limit)}
                $$) AS (ingredient agtype, shared_recipes agtype)
            """)
            for row in cur.fetchall():
                ing = str(row[0]).strip('"')
                weight = int(str(row[1]))
                results["co_occurs"].append({"ingredient": ing, "shared_recipes": weight})

            # SUBSTITUTES_FOR
            cur.execute(f"""
                SELECT * FROM cypher('{GRAPH}', $$
                    MATCH (a:Ingredient {{name: '{safe}'}})-[r:SUBSTITUTES_FOR]-(b:Ingredient)
                    RETURN b.name AS substitute, r.similarity AS similarity
                    ORDER BY r.similarity DESC LIMIT {int(limit)}
                $$) AS (substitute agtype, similarity agtype)
            """)
            for row in cur.fetchall():
                sub = str(row[0]).strip('"')
                sim = float(str(row[1]))
                results["substitutes"].append({"substitute": sub, "similarity": sim})

    finally:
        conn.close()

    return results


@router.get("/{name}/substitutes", response_model=SubstitutesResponse)
async def ingredient_substitutes(name: str, limit: int = 10):
    """
    Return top co-occurring ingredients and name-based substitutes for *name*
    from the Apache AGE culinary_graph.

    No role restriction — graph data is public read-only reference data.
    """
    lower_name = name.lower().strip()
    data = await asyncio.get_event_loop().run_in_executor(
        None, _query_age_sync, lower_name, limit
    )
    return {
        "ingredient": lower_name,
        "co_occurs":  data["co_occurs"],
        "substitutes": data["substitutes"],
    }
