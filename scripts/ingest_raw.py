#!/usr/bin/env python3
"""
scripts/ingest_raw.py

Idempotent ETL: parse RAW_recipes.csv and bulk-load all 8 tables via
PostgreSQL COPY. Re-running truncates and reloads cleanly.

Usage:
    python scripts/ingest_raw.py                   # ingest up to 130,000 recipes
    python scripts/ingest_raw.py --limit 50000     # ingest up to 50,000 recipes
    python scripts/ingest_raw.py --limit 0         # ingest entire CSV (230,186 rows)

The --limit flag caps the number of *accepted* (non-skipped) recipe rows so the
subset is deterministic: row N in the CSV always gets the same recipe_id,
visibility, and author regardless of the chosen limit.

Environment variables (defaults shown):
    PGHOST=localhost  PGPORT=5432  PGDATABASE=culinary
    PGUSER=postgres   PGPASSWORD=
    CSV_PATH=<project_root>/archive (1)/RAW_recipes.csv

Nutrition list index order (from Food.com dataset):
    [0] calories  [1] total_fat_pdv  [2] sugar_pdv  [3] sodium_pdv
    [4] protein_pdv  [5] saturated_fat_pdv  [6] carbohydrates_pdv

Visibility assignment (deterministic by row index, not random):
    idx % 20 in [0..7]   → public  (40 %)
    idx % 20 in [8..18]  → private (55 %)
    idx % 20 == 19       → draft   ( 5 %)
"""

import argparse
import ast
import csv
import io
import os
import sys
import time
from pathlib import Path

try:
    import psycopg2
except ImportError:
    sys.exit("psycopg2 not installed: pip install psycopg2-binary")

# ── Configuration ──────────────────────────────────────────────────────────────
BASE_DIR = Path(__file__).resolve().parent.parent
CSV_PATH = Path(
    os.getenv("CSV_PATH", str(BASE_DIR / "archive (1)" / "RAW_recipes.csv"))
)

DB = dict(
    host=os.getenv("PGHOST", "localhost"),
    port=int(os.getenv("PGPORT", "5432")),
    dbname=os.getenv("PGDATABASE", "culinary"),
    user=os.getenv("PGUSER", "postgres"),
    password=os.getenv("PGPASSWORD", ""),
)

# 40 % public · 55 % private · 5 % draft — deterministic by row index
_VIS = ["public"] * 8 + ["private"] * 11 + ["draft"] * 1  # len == 20


# ── COPY helpers ───────────────────────────────────────────────────────────────
def _escape(s: str) -> str:
    """Escape a string for PostgreSQL TEXT-format COPY."""
    return (
        s.replace("\\", "\\\\")
         .replace("\t", "\\t")
         .replace("\n", "\\n")
         .replace("\r", "\\r")
    )


def _pg(v) -> str:
    """Convert a Python value to a PostgreSQL TEXT-format COPY token."""
    if v is None:
        return "\\N"
    if isinstance(v, bool):
        return "t" if v else "f"
    return _escape(str(v))


def bulk_copy(conn, table: str, columns: list, rows: list) -> int:
    """Stream *rows* into *table* via COPY … FROM STDIN (text format)."""
    if not rows:
        return 0
    buf = io.StringIO()
    for row in rows:
        buf.write("\t".join(_pg(v) for v in row) + "\n")
    buf.seek(0)
    col_list = ", ".join(columns)
    with conn.cursor() as cur:
        cur.copy_expert(
            f"COPY {table} ({col_list}) FROM STDIN WITH (FORMAT text, NULL '\\N')",
            buf,
        )
    return len(rows)


def safe_literal(value: str) -> list:
    """ast.literal_eval with fallback to empty list."""
    try:
        result = ast.literal_eval(value.strip())
        return result if isinstance(result, list) else []
    except Exception:
        return []


# ── Main entry point ───────────────────────────────────────────────────────────
def main() -> None:
    parser = argparse.ArgumentParser(
        description="Idempotent ETL: load RAW_recipes.csv into the culinary DB."
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=130_000,
        metavar="N",
        help="Max accepted recipes to ingest (0 = all). Default: 130000.",
    )
    args = parser.parse_args()
    limit = args.limit if args.limit > 0 else float("inf")

    print(f"Connecting → {DB['host']}:{DB['port']}/{DB['dbname']} …")
    print(f"Limit: {args.limit if args.limit > 0 else 'unlimited'} recipes")
    conn = psycopg2.connect(**DB)
    conn.autocommit = False

    try:
        _load(conn, limit)
        conn.commit()
        print("\n✓ Transaction committed.")

        # ANALYZE and verification must run outside a transaction block
        conn.autocommit = True
        _verify_counts(conn)
        _analyze(conn)
        _benchmarks(conn)

    except Exception as exc:
        conn.rollback()
        print(f"\nERROR — rolled back: {exc}", file=sys.stderr)
        raise
    finally:
        conn.close()


# ── Load phase ─────────────────────────────────────────────────────────────────
def _load(conn, limit) -> None:
    with conn.cursor() as cur:

        # 1. Idempotent reset ─────────────────────────────────────────────────
        print("Truncating existing data …")
        cur.execute(
            "TRUNCATE user_favorites, recipe_tags, recipe_steps, "
            "recipe_ingredients, recipes, users, ingredients, tags CASCADE"
        )

        # 2. Parse CSV ────────────────────────────────────────────────────────
        if not CSV_PATH.exists():
            raise FileNotFoundError(f"CSV not found: {CSV_PATH}")

        print(f"Parsing {CSV_PATH} …")
        t0 = time.monotonic()

        contributor_map: dict[str, int] = {}  # contributor_id_str → user_id
        ingredient_map:  dict[str, int] = {}  # ingredient_name    → ingredient_id
        tag_map:         dict[str, int] = {}  # tag_name           → tag_id

        user_rows:       list = []
        ingredient_rows: list = []
        tag_rows:        list = []
        recipe_rows:     list = []
        ri_rows:         list = []  # recipe_ingredients
        rs_rows:         list = []  # recipe_steps
        rt_rows:         list = []  # recipe_tags

        ri_seen: set = set()  # (recipe_id, ingredient_id) — PK dedup
        rt_seen: set = set()  # (recipe_id, tag_id)        — PK dedup

        skipped  = 0
        accepted = 0   # counts only successfully processed rows
        next_uid = 1
        next_iid = 1
        next_tid = 1

        with open(CSV_PATH, encoding="utf-8", newline="") as fh:
            reader = csv.DictReader(fh)
            for idx, row in enumerate(reader):
                # Stop once we've accepted the requested number of recipes
                if accepted >= limit:
                    break
                if idx % 10_000 == 0:
                    print(f"  … {idx:,} read / {accepted:,} accepted", end="\r", flush=True)

                # Required fields
                title = row.get("name", "").strip()
                if not title:
                    skipped += 1
                    continue

                try:
                    recipe_id = int(row["id"])
                    minutes   = max(0, int(row["minutes"]))
                except (ValueError, KeyError):
                    skipped += 1
                    continue

                steps       = safe_literal(row.get("steps",       "[]"))
                ingredients = safe_literal(row.get("ingredients", "[]"))
                tags        = safe_literal(row.get("tags",        "[]"))
                nutrition   = safe_literal(row.get("nutrition",   "[]"))

                # Nutrition extractor — returns None for missing / negative values
                def _n(i):
                    try:
                        v = float(nutrition[i])
                        return round(v, 2) if v >= 0 else None
                    except Exception:
                        return None

                created_at  = row.get("submitted",   "").strip() or None
                description = row.get("description", "").strip() or None
                visibility  = _VIS[idx % 20]

                # ── Users (deduplicate by contributor_id) ─────────────────
                contrib = row.get("contributor_id", "").strip()
                if contrib not in contributor_map:
                    contributor_map[contrib] = next_uid
                    user_rows.append((
                        next_uid,
                        f"user_{contrib}",
                        "creator",
                        created_at or "2000-01-01",
                    ))
                    next_uid += 1
                author_id = contributor_map[contrib]

                # ── Recipes ───────────────────────────────────────────────
                recipe_rows.append((
                    recipe_id, author_id, title, description,
                    minutes,
                    _n(0),  # calories
                    _n(1),  # total_fat_pdv
                    _n(2),  # sugar_pdv
                    _n(3),  # sodium_pdv
                    _n(4),  # protein_pdv
                    _n(5),  # saturated_fat_pdv
                    _n(6),  # carbohydrates_pdv
                    created_at,
                    visibility,
                ))

                # ── Ingredients ───────────────────────────────────────────
                for raw in ingredients:
                    name = str(raw).lower().strip()
                    if not name:
                        continue
                    if name not in ingredient_map:
                        ingredient_map[name] = next_iid
                        ingredient_rows.append((next_iid, name, None, False))
                        next_iid += 1
                    pair = (recipe_id, ingredient_map[name])
                    if pair not in ri_seen:
                        ri_seen.add(pair)
                        ri_rows.append(pair)

                # ── Steps ─────────────────────────────────────────────────
                for step_num, inst in enumerate(steps, start=1):
                    text = str(inst).strip()
                    if text:
                        rs_rows.append((recipe_id, step_num, text))

                # ── Tags ──────────────────────────────────────────────────
                for raw in tags:
                    name = str(raw).lower().strip()
                    if not name:
                        continue
                    if name not in tag_map:
                        tag_map[name] = next_tid
                        tag_rows.append((next_tid, name))
                        next_tid += 1
                    pair = (recipe_id, tag_map[name])
                    if pair not in rt_seen:
                        rt_seen.add(pair)
                        rt_rows.append(pair)

                accepted += 1

        elapsed = time.monotonic() - t0
        print(
            f"\nParsed {len(recipe_rows):,} recipes "
            f"({skipped} skipped, {idx+1:,} CSV rows read) in {elapsed:.1f}s"
        )
        print(
            f"  users={len(user_rows):,}  "
            f"ingredients={len(ingredient_rows):,}  "
            f"tags={len(tag_rows):,}  "
            f"recipe_ingredients={len(ri_rows):,}  "
            f"recipe_steps={len(rs_rows):,}  "
            f"recipe_tags={len(rt_rows):,}"
        )

        # 3. COPY into all 8 tables ───────────────────────────────────────
        load_plan = [
            ("users",              "users",
             ["user_id", "display_name", "role", "created_at"],
             user_rows),

            ("ingredients",        "ingredients",
             ["ingredient_id", "ingredient_name", "is_nut", "allergen_reviewed"],
             ingredient_rows),

            ("tags",               "tags",
             ["tag_id", "tag_name"],
             tag_rows),

            ("recipes",            "recipes",
             ["recipe_id", "author_id", "title", "description",
              "minutes", "calories", "total_fat_pdv", "sugar_pdv",
              "sodium_pdv", "protein_pdv", "saturated_fat_pdv",
              "carbohydrates_pdv", "created_at", "visibility"],
             recipe_rows),

            ("recipe_ingredients", "recipe_ingredients",
             ["recipe_id", "ingredient_id"],
             ri_rows),

            ("recipe_steps",       "recipe_steps",
             ["recipe_id", "step_number", "instruction"],
             rs_rows),

            ("recipe_tags",        "recipe_tags",
             ["recipe_id", "tag_id"],
             rt_rows),
        ]

        for label, table, cols, data in load_plan:
            print(f"  COPY {label:20s} {len(data):>9,} rows …")
            t1 = time.monotonic()
            bulk_copy(conn, table, cols, data)
            print(f"       done in {(time.monotonic()-t1)*1000:.0f} ms")

        # 4. Sync identity sequences ──────────────────────────────────────
        print("Syncing sequences …")
        cur.execute("SELECT setval('users_user_id_seq',       %s, false)", (next_uid,))
        cur.execute("SELECT setval('ingredients_ingredient_id_seq', %s, false)", (next_iid,))
        cur.execute("SELECT setval('tags_tag_id_seq',         %s, false)", (next_tid,))
        # recipes_recipe_id_seq: set to current max so new inserts don't collide
        cur.execute(
            "SELECT setval('recipes_recipe_id_seq', "
            "(SELECT MAX(recipe_id) FROM recipes), true)"
        )
        print("✓ Sequences synced.")


# ── Row-count verification ─────────────────────────────────────────────────────
def _verify_counts(conn) -> None:
    """Print exact row counts for all 8 tables and visibility breakdown."""
    tables = [
        "users", "ingredients", "tags", "recipes",
        "recipe_ingredients", "recipe_steps", "recipe_tags", "user_favorites",
    ]
    sep = "=" * 72
    print(f"\n{sep}")
    print("ROW COUNTS — post-load verification")
    print(sep)
    print(f"  {'table':<24} {'rows':>12}")
    print(f"  {'-'*24} {'-'*12}")
    with conn.cursor() as cur:
        for t in tables:
            cur.execute(f"SELECT COUNT(*) FROM {t}")
            (n,) = cur.fetchone()
            print(f"  {t:<24} {n:>12,}")

        print()
        cur.execute(
            "SELECT visibility, COUNT(*) AS n "
            "FROM recipes GROUP BY visibility ORDER BY visibility"
        )
        print(f"  {'visibility':<24} {'recipes':>12}")
        print(f"  {'-'*24} {'-'*12}")
        for vis, n in cur.fetchall():
            print(f"  {vis:<24} {n:>12,}")
    print(sep)


# ── Post-load maintenance ──────────────────────────────────────────────────────
def _analyze(conn) -> None:
    """
    Run VACUUM FREEZE + ANALYZE on the tables that drive benchmark queries.

    Why VACUUM FREEZE (not just ANALYZE):
    After a bulk COPY PostgreSQL leaves the visibility map empty — Index Only
    Scans fall back to heap fetches until VACUUM confirms every tuple is
    visible to all transactions.  VACUUM FREEZE scans every page, sets the
    all-visible bits, and eliminates those heap fetches (verified: Heap
    Fetches drop from ~20k to 0 on recipe_ingredients after the freeze).

    recipe_steps is included because Q3's recipe_steps_pkey scan benefits
    from the same treatment.  users is small but needed for Q3's hash join.
    """
    # Tables with large Index Only Scans — freeze first to populate visibility map
    freeze_tables = ["recipe_ingredients", "recipe_steps", "recipes", "users"]
    analyze_all   = (
        "users, ingredients, tags, recipes, "
        "recipe_ingredients, recipe_steps, recipe_tags, user_favorites"
    )

    print("\nRunning VACUUM FREEZE on key tables (populates visibility map) …")
    t0 = time.monotonic()
    with conn.cursor() as cur:
        for t in freeze_tables:
            cur.execute(f"VACUUM FREEZE ANALYZE {t}")
            print(f"  VACUUM FREEZE {t}")
        cur.execute(f"ANALYZE {analyze_all}")
    print(f"✓ Vacuum + ANALYZE complete in {(time.monotonic()-t0)*1000:.0f} ms.")

    # Create/refresh the partial covering index used by public_author_profiles
    # view in Q3.  The security_barrier option on the view prevents predicate
    # push-down (author_id = ?) into the users scan, so the planner always does
    # a full seq-scan → hash-join.  This index has no effect until PostgreSQL
    # gains the ability to push through security_barrier views, but we create it
    # now so it is available once that changes or the view is restructured.
    print("Ensuring users_creator_admin_cover_idx exists …")
    with conn.cursor() as cur:
        cur.execute("""
            CREATE INDEX IF NOT EXISTS users_creator_admin_cover_idx
              ON users (user_id, display_name)
             WHERE role IN ('creator', 'admin')
        """)
    print("✓ Index ready.")


# ── Benchmark queries ──────────────────────────────────────────────────────────
# Execution times from the 12,000-row fixture baseline (Interim Report §4)
_BASELINES_MS = [16.7, 5.4, 0.45]
# Flag a query as a regression if it is >3× its baseline
_REGRESSION_FACTOR = 3.0


def _benchmarks(conn) -> None:
    """
    Re-run the 3 project benchmark queries with EXPLAIN (ANALYZE, BUFFERS)
    and compare against the 12k-fixture baseline timings.
    """
    # Representative pantry — common ingredients present in Food.com dataset
    pantry = [
        "salt", "butter", "sugar", "eggs", "flour",
        "water", "onion", "garlic", "olive oil", "black pepper",
    ]

    queries = [
        (
            "Query 1 — Pantry matching (public, ≤30 min, ≤500 cal)",
            """
            EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT)
            WITH pantry AS (
              SELECT ingredient_id
              FROM   ingredients
              WHERE  ingredient_name = ANY(%s)
            )
            SELECT r.recipe_id, r.title, r.minutes, r.calories
            FROM   recipes r
            WHERE  r.visibility = 'public'
              AND  r.minutes   <= 30
              AND  r.calories  <= 500
              AND  NOT EXISTS (
                     SELECT 1
                     FROM   recipe_ingredients ri
                     WHERE  ri.recipe_id      = r.recipe_id
                       AND  ri.ingredient_id NOT IN (SELECT ingredient_id FROM pantry)
                   )
            ORDER  BY r.minutes, r.calories
            LIMIT  10
            """,
            (pantry,),
        ),
        (
            "Query 2 — Dietary filter (public, nut-free, ≤300 cal, ≤30 min)",
            """
            EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT)
            SELECT r.recipe_id, r.title, r.calories, r.minutes
            FROM   recipes r
            WHERE  r.visibility = 'public'
              AND  r.calories  <= 300
              AND  r.minutes   <= 30
              AND  NOT EXISTS (
                     SELECT 1
                     FROM   recipe_ingredients ri
                     JOIN   ingredients i ON i.ingredient_id = ri.ingredient_id
                     WHERE  ri.recipe_id = r.recipe_id
                       AND  (    i.is_nut IS NULL
                             OR  NOT i.allergen_reviewed
                             OR  i.is_nut = true)
                   )
            ORDER  BY r.calories, r.minutes
            LIMIT  10
            """,
            None,
        ),
        (
            "Query 3 — Cooking steps retrieval (single public recipe)",
            """
            EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT)
            SELECT r.title, r.description, r.minutes, r.calories,
                   rs.step_number, rs.instruction,
                   p.display_name AS author_name
            FROM   recipes r
            JOIN   recipe_steps          rs ON rs.recipe_id = r.recipe_id
            JOIN   public_author_profiles p ON p.user_id    = r.author_id
            WHERE  r.recipe_id = (
                     SELECT recipe_id
                     FROM   recipes
                     WHERE  visibility = 'public'
                     LIMIT  1
                   )
            ORDER  BY rs.step_number
            """,
            None,
        ),
    ]

    sep = "=" * 72
    print(f"\n{sep}")
    print("BENCHMARK QUERIES — EXPLAIN (ANALYZE, BUFFERS)")
    print(f"  Baselines (12k fixtures): Q1={_BASELINES_MS[0]} ms  "
          f"Q2={_BASELINES_MS[1]} ms  Q3={_BASELINES_MS[2]} ms")
    print(sep)

    regressions = []
    with conn.cursor() as cur:
        for i, (label, sql_text, params) in enumerate(queries):
            baseline = _BASELINES_MS[i]
            print(f"\n── {label} ──")
            t0 = time.monotonic()
            cur.execute(sql_text, params)
            lines = cur.fetchall()
            wall_ms = (time.monotonic() - t0) * 1000
            delta = wall_ms - baseline
            flag = ""
            if wall_ms > baseline * _REGRESSION_FACTOR:
                flag = "  ⚠  REGRESSION — index tuning needed"
                regressions.append((label, baseline, wall_ms))
            print(
                f"   wall-clock : {wall_ms:.1f} ms  "
                f"(baseline {baseline} ms, Δ{delta:+.1f} ms){flag}"
            )
            for (line,) in lines:
                print(f"   {line}")

    print(f"\n{sep}")
    if regressions:
        print("REGRESSIONS DETECTED — see query plans above for tuning guidance.")
        for label, base, actual in regressions:
            print(f"  {label}")
            print(f"    baseline {base:.1f} ms → actual {actual:.1f} ms "
                  f"({actual/base:.1f}×)")
        print(
            "\nCommon fixes:\n"
            "  • Q1 slow  → ensure recipes_public_time_calories_idx is used;\n"
            "               consider adding a covering index on recipe_ingredients(recipe_id, ingredient_id)\n"
            "  • Q2 slow  → partial index on recipes WHERE visibility='public' AND calories<=300;\n"
            "               or a GIN index on ingredients(is_nut) if selectivity is low\n"
            "  • Q3 slow  → verify PK lookups on recipe_steps and users are index-only scans"
        )
    else:
        print("All queries within 3× of baseline. ✓")
    print("Done.")


if __name__ == "__main__":
    main()
