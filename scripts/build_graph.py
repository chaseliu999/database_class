#!/usr/bin/env python3
"""
scripts/build_graph.py

Build an Apache AGE property graph (culinary_graph) in the native PG18 instance
(port 5432, same DB as relational data) using ingredient co-occurrence data
extracted from the culinary schema.

AGE 1.8.0 is installed natively on the same Homebrew PG18 instance — no Docker
needed. SRC and AGE both point to the same DB; they are kept separate in case
you later want to split them.

Graph schema
────────────
  (:Ingredient {id, name})                        — one vertex per unique ingredient
  (:Recipe     {id, title, visibility, calories}) — public recipes only (subset)
  (:Recipe)-[:USES {step_count}]->(:Ingredient)  — recipe uses ingredient
  (:Ingredient)-[:CO_OCCURS {weight}]-(:Ingredient)
      weight = # public recipes both appear in; threshold ≥ 10
  (:Ingredient)-[:SUBSTITUTES_FOR {similarity}]-(:Ingredient)
      heuristic: ingredients sharing the same "base word" (first token)
      that each appear in ≥ 20 recipes — e.g., butter ↔ unsalted butter

Usage:
    python3 scripts/build_graph.py

Environment variables (defaults shown):
    PG_HOST=localhost   PG_PORT=5432   PG_DB=culinary
    PG_USER=liumin      PG_PASS=
"""

import os
import sys
import time

try:
    import psycopg2
    from psycopg2.extras import execute_values
except ImportError:
    sys.exit("pip install psycopg2-binary")

# ── Connection configs ─────────────────────────────────────────────────────────
SRC = dict(   # native PG18 — source of relational data
    host=os.getenv("PG_HOST",  "localhost"),
    port=int(os.getenv("PG_PORT", "5432")),
    dbname=os.getenv("PG_DB",  "culinary"),
    user=os.getenv("PG_USER",  "liumin"),
    password=os.getenv("PG_PASS", ""),
)

AGE = dict(   # native PG18 — AGE is installed here alongside pgvector
    host=os.getenv("AGE_HOST", "localhost"),
    port=int(os.getenv("AGE_PORT", "5432")),
    dbname=os.getenv("AGE_DB", "culinary"),
    user=os.getenv("AGE_USER", "liumin"),
    password=os.getenv("AGE_PASS", ""),
)

GRAPH        = "culinary_graph"
CO_THRESHOLD = 10    # min shared-recipe count for CO_OCCURS edge
SUB_MIN_FREQ = 20    # min recipe count for SUBSTITUTES_FOR candidates


# ── AGE helpers ────────────────────────────────────────────────────────────────
def age_conn() -> psycopg2.extensions.connection:
    """Open a connection to the AGE PG16 instance with the right search_path."""
    conn = psycopg2.connect(**AGE)
    conn.autocommit = True
    with conn.cursor() as cur:
        cur.execute("LOAD 'age'")
        cur.execute("SET search_path = ag_catalog, public")
    return conn


def cypher(conn, query: str, params: tuple = ()) -> list:
    """Execute a Cypher query and return all rows."""
    with conn.cursor() as cur:
        cur.execute(query, params)
        return cur.fetchall() if cur.description else []


def cypher_exec(conn, query: str) -> None:
    """Execute a Cypher statement, discarding results."""
    with conn.cursor() as cur:
        cur.execute(query)


# ── Step 1: Extract data from native PG18 ─────────────────────────────────────
def extract_from_relational() -> dict:
    """
    Pull all graph-relevant data from the native PG18 (culinary) database.
    Returns a dict with:
      ingredients  : list of (id, name)
      recipes      : list of (id, title, visibility, calories)  — public only
      uses         : list of (recipe_id, ingredient_id)
      co_occurs    : list of (id_a, id_b, weight)
      substitutes  : list of (id_a, id_b, similarity_score)
    """
    print(f"\nConnecting to native PG18 ({SRC['host']}:{SRC['port']}/{SRC['dbname']}) …")
    src = psycopg2.connect(**SRC)

    with src.cursor() as cur:

        # ── Ingredients ───────────────────────────────────────────────────────
        print("  Fetching ingredients …")
        cur.execute("SELECT ingredient_id, ingredient_name FROM ingredients ORDER BY ingredient_id")
        ingredients = cur.fetchall()
        print(f"    {len(ingredients):,} ingredients")

        # ── Public recipes (capped at 10k to keep graph manageable) ──────────
        print("  Fetching public recipes (up to 10k) …")
        cur.execute("""
            SELECT recipe_id, title, visibility, calories
            FROM   recipes
            WHERE  visibility = 'public'
            ORDER  BY recipe_id
            LIMIT  10000
        """)
        recipes = cur.fetchall()
        public_ids = tuple(r[0] for r in recipes)
        print(f"    {len(recipes):,} public recipes")

        # ── USES edges (recipe → ingredient, only for public recipes above) ───
        print("  Fetching USES edges …")
        cur.execute("""
            SELECT ri.recipe_id, ri.ingredient_id
            FROM   recipe_ingredients ri
            WHERE  ri.recipe_id = ANY(%s)
        """, (list(public_ids),))
        uses = cur.fetchall()
        print(f"    {len(uses):,} USES edges")

        # ── CO_OCCURS: ingredient pairs sharing ≥ CO_THRESHOLD public recipes ─
        print(f"  Computing CO_OCCURS (threshold ≥ {CO_THRESHOLD} shared public recipes) …")
        t0 = time.monotonic()
        cur.execute(f"""
            SELECT a.ingredient_id,
                   b.ingredient_id,
                   COUNT(*) AS co_count
            FROM   recipe_ingredients a
            JOIN   recipe_ingredients b
                   ON  a.recipe_id      = b.recipe_id
                   AND a.ingredient_id  < b.ingredient_id
            JOIN   recipes r ON r.recipe_id = a.recipe_id
            WHERE  r.visibility = 'public'
            GROUP  BY a.ingredient_id, b.ingredient_id
            HAVING COUNT(*) >= {CO_THRESHOLD}
            ORDER  BY co_count DESC
            LIMIT  500000
        """)
        co_occurs = cur.fetchall()
        print(f"    {len(co_occurs):,} CO_OCCURS pairs in {time.monotonic()-t0:.1f}s")

        # ── SUBSTITUTES_FOR: ingredients sharing base word + freq ≥ SUB_MIN ──
        # Heuristic: two ingredients substitute for each other when they share
        # the first word of their name (the "base ingredient") and both appear
        # in enough recipes to be significant.
        # Examples: "butter" ↔ "unsalted butter", "flour" ↔ "cake flour"
        print(f"  Computing SUBSTITUTES_FOR (base-name heuristic, freq ≥ {SUB_MIN_FREQ}) …")
        cur.execute(f"""
            WITH freq AS (
                SELECT ingredient_id, COUNT(*) AS recipe_count
                FROM   recipe_ingredients
                JOIN   recipes USING (recipe_id)
                WHERE  recipes.visibility = 'public'
                GROUP  BY ingredient_id
                HAVING COUNT(*) >= {SUB_MIN_FREQ}
            )
            SELECT
                a.ingredient_id,
                b.ingredient_id,
                ROUND(
                    LEAST(fa.recipe_count, fb.recipe_count)::numeric
                    / GREATEST(fa.recipe_count, fb.recipe_count), 4
                ) AS similarity
            FROM   ingredients a
            JOIN   ingredients b
                   ON  a.ingredient_id < b.ingredient_id
                   AND split_part(a.ingredient_name, ' ', 1)
                       = split_part(b.ingredient_name, ' ', 1)
                   AND a.ingredient_name <> b.ingredient_name
            JOIN   freq fa ON fa.ingredient_id = a.ingredient_id
            JOIN   freq fb ON fb.ingredient_id = b.ingredient_id
            ORDER  BY similarity DESC
            LIMIT  50000
        """)
        substitutes = cur.fetchall()
        print(f"    {len(substitutes):,} SUBSTITUTES_FOR pairs")

    src.close()
    return dict(
        ingredients=ingredients,
        recipes=recipes,
        uses=uses,
        co_occurs=co_occurs,
        substitutes=substitutes,
    )


# ── Step 2: Build the AGE graph ────────────────────────────────────────────────
def build_age_graph(data: dict) -> None:
    print(f"\nConnecting to AGE ({AGE['host']}:{AGE['port']}/{AGE['dbname']}) …")
    conn = age_conn()

    # ── Drop + re-create graph (idempotent) ───────────────────────────────────
    print(f"  Creating graph '{GRAPH}' (drop if exists) …")
    with conn.cursor() as cur:
        # Drop existing graph if present
        try:
            cur.execute(f"SELECT drop_graph('{GRAPH}', true)")
        except Exception:
            conn.autocommit = False
            conn.rollback()
            conn.autocommit = True
        cur.execute(f"SELECT create_graph('{GRAPH}')")
    print(f"  ✓ Graph '{GRAPH}' created")

    # ── :Ingredient vertices ──────────────────────────────────────────────────
    print(f"  Loading {len(data['ingredients']):,} :Ingredient vertices …")
    t0 = time.monotonic()
    with conn.cursor() as cur:
        for iid, name in data['ingredients']:
            # Escape single quotes in ingredient names
            safe_name = name.replace("'", "\\'")
            cur.execute(f"""
                SELECT * FROM cypher('{GRAPH}', $$
                    CREATE (:Ingredient {{id: {iid}, name: '{safe_name}'}})
                $$) AS (v agtype)
            """)
    print(f"  ✓ Ingredient vertices in {time.monotonic()-t0:.1f}s")

    # ── :Recipe vertices ──────────────────────────────────────────────────────
    print(f"  Loading {len(data['recipes']):,} :Recipe vertices …")
    t0 = time.monotonic()
    with conn.cursor() as cur:
        for rid, title, vis, cal in data['recipes']:
            safe_title = title.replace("'", "\\'").replace("\\", "\\\\")
            cal_val = float(cal) if cal is not None else 0.0
            cur.execute(f"""
                SELECT * FROM cypher('{GRAPH}', $$
                    CREATE (:Recipe {{
                        id: {rid},
                        title: '{safe_title}',
                        visibility: '{vis}',
                        calories: {cal_val}
                    }})
                $$) AS (v agtype)
            """)
    print(f"  ✓ Recipe vertices in {time.monotonic()-t0:.1f}s")

    # ── :USES edges ───────────────────────────────────────────────────────────
    print(f"  Loading {len(data['uses']):,} :USES edges …")
    t0 = time.monotonic()
    with conn.cursor() as cur:
        for recipe_id, ingr_id in data['uses']:
            cur.execute(f"""
                SELECT * FROM cypher('{GRAPH}', $$
                    MATCH (r:Recipe     {{id: {recipe_id}}}),
                          (i:Ingredient {{id: {ingr_id}}})
                    CREATE (r)-[:USES]->(i)
                $$) AS (e agtype)
            """)
    print(f"  ✓ USES edges in {time.monotonic()-t0:.1f}s")

    # ── :CO_OCCURS edges ──────────────────────────────────────────────────────
    print(f"  Loading {len(data['co_occurs']):,} :CO_OCCURS edges …")
    t0 = time.monotonic()
    with conn.cursor() as cur:
        for id_a, id_b, weight in data['co_occurs']:
            cur.execute(f"""
                SELECT * FROM cypher('{GRAPH}', $$
                    MATCH (a:Ingredient {{id: {id_a}}}),
                          (b:Ingredient {{id: {id_b}}})
                    CREATE (a)-[:CO_OCCURS {{weight: {weight}}}]->(b)
                $$) AS (e agtype)
            """)
    print(f"  ✓ CO_OCCURS edges in {time.monotonic()-t0:.1f}s")

    # ── :SUBSTITUTES_FOR edges ────────────────────────────────────────────────
    print(f"  Loading {len(data['substitutes']):,} :SUBSTITUTES_FOR edges …")
    t0 = time.monotonic()
    with conn.cursor() as cur:
        for id_a, id_b, sim in data['substitutes']:
            cur.execute(f"""
                SELECT * FROM cypher('{GRAPH}', $$
                    MATCH (a:Ingredient {{id: {id_a}}}),
                          (b:Ingredient {{id: {id_b}}})
                    CREATE (a)-[:SUBSTITUTES_FOR {{similarity: {float(sim)}}}]->(b)
                $$) AS (e agtype)
            """)
    print(f"  ✓ SUBSTITUTES_FOR edges in {time.monotonic()-t0:.1f}s")

    conn.close()


# ── Step 3: Verify ─────────────────────────────────────────────────────────────
def verify_graph() -> None:
    print(f"\n{'='*60}")
    print("GRAPH VERIFICATION — Cypher queries")
    print(f"{'='*60}")
    conn = age_conn()

    checks = [
        (
            "Vertex counts by label",
            f"""
            SELECT * FROM cypher('{GRAPH}', $$
                MATCH (n)
                RETURN label(n) AS label, count(n) AS count
            $$) AS (label agtype, count agtype)
            """,
        ),
        (
            "Edge counts by type",
            f"""
            SELECT * FROM cypher('{GRAPH}', $$
                MATCH ()-[e]->()
                RETURN type(e) AS rel_type, count(e) AS count
            $$) AS (rel_type agtype, count agtype)
            """,
        ),
        (
            "Top 10 most co-occurring ingredients with 'butter'",
            f"""
            SELECT * FROM cypher('{GRAPH}', $$
                MATCH (a:Ingredient {{name: 'butter'}})-[r:CO_OCCURS]-(b:Ingredient)
                RETURN b.name AS ingredient, r.weight AS shared_recipes
                ORDER BY r.weight DESC
                LIMIT 10
            $$) AS (ingredient agtype, shared_recipes agtype)
            """,
        ),
        (
            "Substitutes for 'butter' (base-name heuristic)",
            f"""
            SELECT * FROM cypher('{GRAPH}', $$
                MATCH (a:Ingredient {{name: 'butter'}})-[r:SUBSTITUTES_FOR]-(b:Ingredient)
                RETURN b.name AS substitute, r.similarity AS similarity
                ORDER BY r.similarity DESC
                LIMIT 10
            $$) AS (substitute agtype, similarity agtype)
            """,
        ),
        (
            "2-hop ingredient path: butter → ? → flour",
            f"""
            SELECT * FROM cypher('{GRAPH}', $$
                MATCH (a:Ingredient {{name: 'butter'}})-[:CO_OCCURS*2]-(b:Ingredient {{name: 'flour'}})
                RETURN count(a) AS paths_found
            $$) AS (paths_found agtype)
            """,
        ),
    ]

    with conn.cursor() as cur:
        for label, sql in checks:
            print(f"\n── {label} ──")
            try:
                cur.execute(sql)
                rows = cur.fetchall()
                for row in rows:
                    print("  ", "  ".join(str(c) for c in row))
                if not rows:
                    print("  (no results)")
            except Exception as e:
                print(f"  ERROR: {e}")

    conn.close()
    print(f"\n{'='*60}")
    print("Graph verification complete.")


# ── Entry point ────────────────────────────────────────────────────────────────
def main() -> None:
    data = extract_from_relational()
    build_age_graph(data)
    verify_graph()
    print("\nDone.")


if __name__ == "__main__":
    main()
