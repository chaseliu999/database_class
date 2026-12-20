#!/usr/bin/env python3
"""
scripts/build_embeddings.py

Generate and store 384-dim sentence embeddings for every recipe in the culinary DB
using the all-MiniLM-L6-v2 model, then build an HNSW index for fast ANN search.

Embedding text (capped to keep token count ≤128):
    "{title}. Tags: {up-to-8 tags}. Ingredients: {up-to-10 ingredients}"

Design choices:
  • Streams recipes in CHUNK rows — avoids loading 130k texts into RAM.
  • Per-chunk SQL uses 3 flat joins (no correlated subqueries) for speed.
  • Device priority: MPS (Apple Silicon) → CUDA → CPU.
    Pass --device cpu to skip MPS if Metal kernel compilation hangs.
  • Writes each chunk back to DB immediately (progress survives a crash).
  • HNSW index built once at the end.

Usage:
    python3 scripts/build_embeddings.py                 # embed only un-embedded
    python3 scripts/build_embeddings.py --force         # re-embed everything
    python3 scripts/build_embeddings.py --device cpu    # force CPU (reliable)
    python3 scripts/build_embeddings.py --chunk 5000 --batch 256

Environment variables (defaults shown):
    PGHOST=localhost  PGPORT=5432  PGDATABASE=culinary
    PGUSER=liumin     PGPASSWORD=
"""

import argparse
import os
import sys
import time
from collections import defaultdict

import numpy as np

try:
    import psycopg2
    from psycopg2.extras import execute_values
except ImportError:
    sys.exit("pip install psycopg2-binary")

try:
    import torch
    from sentence_transformers import SentenceTransformer
except ImportError:
    sys.exit("pip install sentence-transformers")

# ── Config ─────────────────────────────────────────────────────────────────────
MODEL_NAME = "all-MiniLM-L6-v2"
EMBED_DIM  = 384

DB = dict(
    host=os.getenv("PGHOST",     "localhost"),
    port=int(os.getenv("PGPORT", "5432")),
    dbname=os.getenv("PGDATABASE", "culinary"),
    user=os.getenv("PGUSER",     "liumin"),
    password=os.getenv("PGPASSWORD", ""),
)


def pick_device(override: str | None) -> str:
    if override:
        return override
    if torch.backends.mps.is_available():
        # Warm-probe MPS with a tiny tensor; fall back to CPU if it stalls
        try:
            import signal
            def _timeout(sig, frame):
                raise TimeoutError
            signal.signal(signal.SIGALRM, _timeout)
            signal.alarm(10)                     # 10-second probe
            t = torch.ones(1, device="mps")
            _ = (t + t).cpu()
            signal.alarm(0)
            return "mps"
        except (TimeoutError, Exception):
            signal.alarm(0)
            print("  MPS probe timed out — falling back to CPU.")
            return "cpu"
    if torch.cuda.is_available():
        return "cuda"
    return "cpu"


def vec_to_pg(arr: np.ndarray) -> str:
    return "[" + ",".join(f"{v:.6f}" for v in arr.tolist()) + "]"


# ── Schema ─────────────────────────────────────────────────────────────────────
def ensure_schema(conn) -> None:
    with conn.cursor() as cur:
        cur.execute("CREATE EXTENSION IF NOT EXISTS vector")
        cur.execute(f"""
            ALTER TABLE recipes
            ADD COLUMN IF NOT EXISTS embedding vector({EMBED_DIM})
        """)
    conn.commit()
    print(f"✓ vector({EMBED_DIM}) column ready.")


# ── Per-chunk data fetch (3 flat queries, no correlated subqueries) ─────────────
def fetch_chunk(conn, min_id: int, chunk: int, force: bool) -> list[tuple]:
    """
    Returns [(recipe_id, text), ...] for the next chunk of recipes.
    Tags and ingredients are limited to 8 and 10 respectively (Python-side).
    """
    null_cond = "" if force else "AND embedding IS NULL"
    with conn.cursor() as cur:
        # 1. Recipe basics
        cur.execute(f"""
            SELECT recipe_id, title
            FROM   recipes
            WHERE  recipe_id > %s {null_cond}
            ORDER  BY recipe_id
            LIMIT  %s
        """, (min_id, chunk))
        recipe_rows = cur.fetchall()

    if not recipe_rows:
        return []

    ids = [r[0] for r in recipe_rows]
    id_to_title = {r[0]: r[1] for r in recipe_rows}

    with conn.cursor() as cur:
        # 2. Tags
        cur.execute("""
            SELECT rt.recipe_id, t.tag_name
            FROM   recipe_tags rt
            JOIN   tags t ON t.tag_id = rt.tag_id
            WHERE  rt.recipe_id = ANY(%s)
            ORDER  BY rt.recipe_id, t.tag_name
        """, (ids,))
        tag_rows = cur.fetchall()

        # 3. Ingredients
        cur.execute("""
            SELECT ri.recipe_id, i.ingredient_name
            FROM   recipe_ingredients ri
            JOIN   ingredients i ON i.ingredient_id = ri.ingredient_id
            WHERE  ri.recipe_id = ANY(%s)
            ORDER  BY ri.recipe_id, i.ingredient_name
        """, (ids,))
        ingr_rows = cur.fetchall()

    # Group
    tags_by_id  = defaultdict(list)
    ingrs_by_id = defaultdict(list)
    for rid, name in tag_rows:
        if len(tags_by_id[rid]) < 8:
            tags_by_id[rid].append(name)
    for rid, name in ingr_rows:
        if len(ingrs_by_id[rid]) < 10:
            ingrs_by_id[rid].append(name)

    # Build text
    result = []
    for rid in ids:
        parts = [id_to_title[rid]]
        if tags_by_id[rid]:
            parts.append("Tags: " + ", ".join(tags_by_id[rid]))
        if ingrs_by_id[rid]:
            parts.append("Ingredients: " + ", ".join(ingrs_by_id[rid]))
        result.append((rid, ". ".join(parts)))
    return result


# ── Write chunk back ───────────────────────────────────────────────────────────
def write_chunk(conn, pairs: list[tuple]) -> None:
    with conn.cursor() as cur:
        execute_values(
            cur,
            """
            UPDATE recipes AS r
               SET embedding = v.emb::vector
              FROM (VALUES %s) AS v(recipe_id, emb)
             WHERE r.recipe_id = v.recipe_id::bigint
            """,
            pairs,
            page_size=len(pairs),
        )
    conn.commit()


# ── Main ───────────────────────────────────────────────────────────────────────
def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--force",  action="store_true")
    parser.add_argument("--device", default=None, help="cpu | mps | cuda")
    parser.add_argument("--chunk",  type=int, default=5000)
    parser.add_argument("--batch",  type=int, default=256)
    args = parser.parse_args()

    device = pick_device(args.device)
    print(f"Device: {device}")

    conn = psycopg2.connect(**DB)
    conn.autocommit = False
    ensure_schema(conn)

    null_cond = "" if args.force else "AND embedding IS NULL"
    with conn.cursor() as cur:
        cur.execute(f"SELECT COUNT(*) FROM recipes WHERE 1=1 {null_cond}")
        (total_todo,) = cur.fetchone()
    print(f"Recipes to embed: {total_todo:,}")
    if total_todo == 0:
        print("Nothing to do. Pass --force to re-embed.")
        conn.close()
        return

    # ── Load model ────────────────────────────────────────────────────────────
    print(f"Loading {MODEL_NAME} on {device} …")
    t0 = time.monotonic()
    model = SentenceTransformer(MODEL_NAME, device=device)

    # Warm-up encode: forces kernel compilation before the main loop
    print("  Warming up model (first encode)…")
    _ = model.encode(["warm up"], show_progress_bar=False)
    print(f"✓ Model ready in {time.monotonic()-t0:.1f}s")

    # ── Stream chunks ─────────────────────────────────────────────────────────
    total_done = 0
    cursor_id  = 0
    t_start    = time.monotonic()

    while True:
        chunk_data = fetch_chunk(conn, cursor_id, args.chunk, args.force)
        if not chunk_data:
            break

        ids   = [r[0] for r in chunk_data]
        texts = [r[1] for r in chunk_data]
        cursor_id = ids[-1]

        t_enc = time.monotonic()
        vecs = model.encode(
            texts,
            batch_size=args.batch,
            show_progress_bar=False,
            normalize_embeddings=True,
            convert_to_numpy=True,
        )
        enc_ms = (time.monotonic() - t_enc) * 1000

        pairs = [(int(rid), vec_to_pg(vec)) for rid, vec in zip(ids, vecs)]
        write_chunk(conn, pairs)

        total_done += len(ids)
        pct = total_done / total_todo * 100
        elapsed = time.monotonic() - t_start
        eta = elapsed / total_done * (total_todo - total_done) if total_done else 0
        rps = total_done / elapsed if elapsed else 0
        print(f"  {total_done:>7,}/{total_todo:,}  {pct:4.1f}%  "
              f"{rps:.0f} rec/s  enc {enc_ms:.0f}ms  ETA {eta:.0f}s", end="\r")

    print(f"\n✓ {total_done:,} embeddings in {time.monotonic()-t_start:.0f}s")

    # ── HNSW index ────────────────────────────────────────────────────────────
    # Re-open connection with autocommit=True (DDL can't run inside a transaction)
    print("Building HNSW index …")
    conn.close()
    conn = psycopg2.connect(**DB)
    conn.autocommit = True
    t0 = time.monotonic()
    with conn.cursor() as cur:
        cur.execute("SET max_parallel_maintenance_workers = 4")
        cur.execute("""
            CREATE INDEX IF NOT EXISTS recipes_embedding_hnsw_idx
              ON recipes
           USING hnsw (embedding vector_cosine_ops)
              WITH (m = 16, ef_construction = 64)
        """)
    print(f"✓ HNSW index in {time.monotonic()-t0:.0f}s")

    with conn.cursor() as cur:
        cur.execute("""
            SELECT COUNT(*) FILTER (WHERE embedding IS NOT NULL), COUNT(*)
            FROM recipes
        """)
        filled, total = cur.fetchone()
    print(f"✓ Coverage: {filled:,}/{total:,} ({filled/total*100:.1f}%)")

    conn.close()
    print("Done.")


if __name__ == "__main__":
    main()
