#!/usr/bin/env python3
"""
scripts/verify_extensions.py

Runs quick verification queries for both pgvector (native PG18) and
Apache AGE (Docker PG16), confirming both work alongside the existing
RLS policies.

Usage:
    python3 scripts/verify_extensions.py
"""

import os
import sys
import time

try:
    import psycopg2
except ImportError:
    sys.exit("pip install psycopg2-binary")

try:
    from sentence_transformers import SentenceTransformer
except ImportError:
    sys.exit("pip install sentence-transformers")

# ── Connection configs ─────────────────────────────────────────────────────────
PG18 = dict(
    host=os.getenv("PGHOST",     "localhost"),
    port=int(os.getenv("PGPORT", "5432")),
    dbname=os.getenv("PGDATABASE", "culinary"),
    user=os.getenv("PGUSER",     "liumin"),
    password=os.getenv("PGPASSWORD", ""),
)

AGE_DB = dict(   # native PG18 — AGE 1.8.0 installed alongside pgvector
    host=os.getenv("AGE_HOST", "localhost"),
    port=int(os.getenv("AGE_PORT", "5432")),
    dbname=os.getenv("AGE_DB", "culinary"),
    user=os.getenv("AGE_USER", "liumin"),
    password=os.getenv("AGE_PASS", ""),
)

GRAPH = "culinary_graph"
sep   = "=" * 68


def banner(title: str) -> None:
    print(f"\n{sep}\n{title}\n{sep}")


# ── pgvector verification ──────────────────────────────────────────────────────
def verify_pgvector() -> None:
    banner("pgvector — semantic recipe search + RLS")

    conn = psycopg2.connect(**PG18)
    conn.autocommit = True

    # Check extension + column
    with conn.cursor() as cur:
        cur.execute("""
            SELECT extversion FROM pg_extension WHERE extname = 'vector'
        """)
        row = cur.fetchone()
        if not row:
            print("  ✗ vector extension not installed")
            return
        print(f"  pgvector version: {row[0]}")

        cur.execute("""
            SELECT COUNT(*) FROM recipes WHERE embedding IS NOT NULL
        """)
        (filled,) = cur.fetchone()
        cur.execute("SELECT COUNT(*) FROM recipes")
        (total,) = cur.fetchone()
        print(f"  Embedding coverage: {filled:,}/{total:,} "
              f"({filled/max(total,1)*100:.1f}%)")

    # Encode a query
    print("\n  Encoding query: 'quick easy chicken dinner with garlic and herbs' …")
    model = SentenceTransformer("all-MiniLM-L6-v2")
    q_vec = model.encode(
        "quick easy chicken dinner with garlic and herbs",
        normalize_embeddings=True,
    )
    q_literal = "[" + ",".join(f"{v:.6f}" for v in q_vec.tolist()) + "]"

    # ── Test 1: Semantic search as superuser ──────────────────────────────────
    print("\n  [1] Semantic search (superuser, public recipes, top-5) ──")
    t0 = time.monotonic()
    with conn.cursor() as cur:
        cur.execute(f"""
            SELECT recipe_id, title,
                   ROUND((1 - (embedding <=> %s::vector))::numeric, 4) AS cosine_sim
            FROM   recipes
            WHERE  visibility = 'public'
              AND  embedding IS NOT NULL
            ORDER  BY embedding <=> %s::vector
            LIMIT  5
        """, (q_literal, q_literal))
        rows = cur.fetchall()
    ms = (time.monotonic() - t0) * 1000
    print(f"     {ms:.1f} ms (pre-index warm-up)")
    for rid, title, sim in rows:
        print(f"     [{rid:>7}] {sim:.4f}  {title[:60]}")

    # ── Test 2: RLS check — set culinary_guest role ───────────────────────────
    print("\n  [2] Same query through RLS as culinary_guest ──")
    conn2 = psycopg2.connect(**PG18)
    conn2.autocommit = False
    with conn2.cursor() as cur:
        cur.execute("SET LOCAL role = culinary_guest")
        # culinary_guest has column-level SELECT on recipe_id, title, visibility, etc.
        # but NOT on embedding → use a CTE workaround via superuser function
        # In real app, embedding comparison happens server-side; here we confirm
        # the guest's RLS filter (visibility='public') is enforced.
        cur.execute("""
            SELECT COUNT(*) FROM recipes
            WHERE  visibility != 'public'
        """)
        (non_public,) = cur.fetchone()
        cur.execute("SELECT COUNT(*) FROM recipes")
        (visible,)    = cur.fetchone()
    conn2.rollback()
    conn2.close()
    print(f"     As culinary_guest: sees {visible:,} rows, "
          f"{non_public:,} non-public (should be 0 — RLS enforced)")

    # ── Test 3: EXPLAIN to verify HNSW index usage ───────────────────────────
    print("\n  [3] EXPLAIN — HNSW index scan ──")
    with conn.cursor() as cur:
        cur.execute(f"""
            EXPLAIN (FORMAT TEXT)
            SELECT recipe_id, title
            FROM   recipes
            WHERE  visibility = 'public'
              AND  embedding IS NOT NULL
            ORDER  BY embedding <=> '{q_literal}'::vector
            LIMIT  5
        """)
        plan = cur.fetchall()
    for (line,) in plan[:8]:
        print(f"     {line}")

    conn.close()


# ── Apache AGE verification ────────────────────────────────────────────────────
def verify_age() -> None:
    banner("Apache AGE — Cypher graph traversal")

    try:
        conn = psycopg2.connect(**AGE_DB)
    except psycopg2.OperationalError as e:
        print(f"  ✗ Could not connect to AGE DB ({AGE_DB['host']}:{AGE_DB['port']}): {e}")
        print("  Is PostgreSQL running?  brew services start postgresql@18")
        return

    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("LOAD 'age'")
        cur.execute("SET search_path = ag_catalog, public")

    checks = [
        (
            "Graph exists",
            f"SELECT * FROM ag_graph WHERE name = '{GRAPH}'",
            False,
        ),
        (
            "Vertex + edge counts",
            f"""
            SELECT * FROM cypher('{GRAPH}', $$
                MATCH (n) RETURN label(n) AS label, count(n) AS n
            $$) AS (label agtype, n agtype)
            """,
            True,
        ),
        (
            "Top co-occurring ingredients with 'butter'",
            f"""
            SELECT * FROM cypher('{GRAPH}', $$
                MATCH (a:Ingredient {{name: 'butter'}})-[r:CO_OCCURS]-(b:Ingredient)
                RETURN b.name, r.weight
                ORDER BY r.weight DESC LIMIT 5
            $$) AS (ingredient agtype, shared_recipes agtype)
            """,
            True,
        ),
        (
            "Substitutes for 'flour'",
            f"""
            SELECT * FROM cypher('{GRAPH}', $$
                MATCH (a:Ingredient {{name: 'flour'}})-[r:SUBSTITUTES_FOR]-(b:Ingredient)
                RETURN b.name, r.similarity
                ORDER BY r.similarity DESC LIMIT 5
            $$) AS (substitute agtype, similarity agtype)
            """,
            True,
        ),
        (
            "Recipes using both 'garlic' and 'olive oil' (2-hop)",
            f"""
            SELECT * FROM cypher('{GRAPH}', $$
                MATCH (r:Recipe)-[:USES]->(a:Ingredient {{name: 'garlic'}}),
                      (r)-[:USES]->(b:Ingredient {{name: 'olive oil'}})
                RETURN r.title, r.calories
                ORDER BY r.calories LIMIT 5
            $$) AS (title agtype, calories agtype)
            """,
            True,
        ),
    ]

    all_pass = True
    with conn.cursor() as cur:
        for label, sql, is_cypher in checks:
            print(f"\n  ── {label} ──")
            try:
                t0 = time.monotonic()
                cur.execute(sql)
                rows = cur.fetchall()
                ms = (time.monotonic() - t0) * 1000
                for row in rows[:6]:
                    print("    ", "  ".join(str(c) for c in row))
                if not rows:
                    print("    (no results)")
                print(f"    [{ms:.1f} ms]")
            except Exception as e:
                print(f"    ✗ ERROR: {e}")
                all_pass = False

    conn.close()
    if all_pass:
        print(f"\n  ✓ All AGE checks passed.")
    else:
        print(f"\n  ✗ Some AGE checks failed — check Docker container logs.")


# ── Main ───────────────────────────────────────────────────────────────────────
def main() -> None:
    verify_pgvector()
    verify_age()
    print(f"\n{sep}")
    print("Verification complete.")
    print(sep)


if __name__ == "__main__":
    main()
