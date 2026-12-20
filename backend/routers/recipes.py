"""
backend/routers/recipes.py

GET  /api/recipes/search        — hybrid: ingredient pantry + calorie/time filters + optional pgvector ANN
GET  /api/recipes/{recipe_id}   — full recipe detail (steps, ingredients, tags)
POST /api/recipes               — create recipe (creator / admin only)

Column-level privilege notes
-----------------------------
culinary_guest may only SELECT:
    recipe_id, title, description, minutes, calories, created_at, visibility
Nutrition columns and author_id are hidden from guests.
Embedding column is hidden from guests → semantic search skipped for guest role.

psycopg3 uses %s positional placeholders (not $N).
Params must be passed in the same order they appear left-to-right in the SQL text.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query

from backend import embedder
from backend.db import get_db, DbCtx
from backend.models import RecipeCreate, RecipeCreated, RecipeDetail, RecipeSummary

router = APIRouter(prefix="/api/recipes", tags=["recipes"])

# Columns culinary_guest is granted SELECT on (column-level privilege)
_GUEST_COLS = (
    "r.recipe_id, r.title, r.description, r.minutes, "
    "r.calories, r.created_at, r.visibility"
)
# All columns: table-level SELECT for member / creator / admin
_FULL_COLS = (
    "r.recipe_id, r.author_id, r.title, r.description, r.minutes, "
    "r.calories, r.total_fat_pdv, r.sugar_pdv, r.sodium_pdv, "
    "r.protein_pdv, r.saturated_fat_pdv, r.carbohydrates_pdv, "
    "r.created_at, r.visibility"
)


# ── GET /api/recipes/search ───────────────────────────────────────────────────

@router.get("/search", response_model=list[RecipeSummary])
async def search_recipes(
    db_ctx: Annotated[DbCtx, Depends(get_db)],
    q: str | None = Query(None, description="Semantic query text (non-guest only)"),
    ingredients: str | None = Query(None, description="Comma-separated pantry ingredient names"),
    max_calories: float | None = Query(None, ge=0),
    max_minutes: int | None = Query(None, ge=0),
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
):
    conn, role, _ = db_ctx
    is_guest = role == "guest"
    col_list = _GUEST_COLS if is_guest else _FULL_COLS

    # SQL is built dynamically because the query shape changes depending on which
    # filters are active. psycopg3 uses positional %s placeholders, so params
    # must be collected in the exact order they appear left-to-right in the
    # final SQL string: SELECT extras → JOIN → WHERE → ORDER BY → LIMIT/OFFSET.
    select_extra_sql = ""
    select_extra_params: list = []

    join_sql = ""
    join_params: list = []

    where_parts: list[str] = []
    where_params: list = []

    order_sql = "r.recipe_id"           # default sort: stable pagination by PK
    order_params: list = []

    # ── Semantic search (non-guest only) ──────────────────────────────────────
    # Guests have no SELECT privilege on the embedding column, so attempting
    # the vector expression would raise a permissions error. Skip entirely.
    if q and not is_guest:
        vec_floats = await embedder.encode(q)   # encode query on thread executor
        vec_lit = embedder.vec_literal(vec_floats)
        # Cosine similarity: 1 - cosine_distance. Rounded to 4 dp for display.
        # vec_lit appears twice: once in SELECT (similarity score), once in
        # ORDER BY (ANN sort). Both must be separate %s params in psycopg3.
        select_extra_sql = ", ROUND((1 - (r.embedding <=> %s::vector))::numeric, 4) AS similarity"
        select_extra_params = [vec_lit]
        order_sql = "r.embedding <=> %s::vector"   # ascending = closest first
        order_params = [vec_lit]
        where_parts.append("r.embedding IS NOT NULL")  # skip un-embedded rows

    # ── Pantry ingredient matching ─────────────────────────────────────────────
    # Count how many of the user-supplied ingredients each recipe uses, then
    # join that count back so we can sort and expose it in the response.
    # An INNER JOIN means only recipes that match at least one ingredient appear.
    if ingredients:
        names = [n.strip().lower() for n in ingredients.split(",") if n.strip()]
        if names:
            join_sql = """
                JOIN (
                    SELECT ri.recipe_id, COUNT(*) AS match_count
                    FROM recipe_ingredients ri
                    JOIN ingredients ing ON ing.ingredient_id = ri.ingredient_id
                    WHERE lower(ing.ingredient_name) = ANY(%s)
                    GROUP BY ri.recipe_id
                ) pantry ON pantry.recipe_id = r.recipe_id
            """
            join_params = [names]
            select_extra_sql += ", pantry.match_count"
            # Pantry match count is the primary sort; semantic distance (if
            # active) is used as a tiebreaker within the same match_count bucket.
            order_sql = f"pantry.match_count DESC, {order_sql}"

    # ── Scalar filters ────────────────────────────────────────────────────────
    if max_calories is not None:
        where_parts.append("r.calories <= %s")
        where_params.append(max_calories)
    if max_minutes is not None:
        where_parts.append("r.minutes <= %s")
        where_params.append(max_minutes)

    where_sql = ("WHERE " + " AND ".join(where_parts)) if where_parts else ""

    # Final param order matches left-to-right %s positions in the SQL string:
    #   1. select_extra_params  — vector literal for similarity score (SELECT clause)
    #   2. join_params          — ingredient name array (JOIN subquery)
    #   3. where_params         — scalar bounds (WHERE clause)
    #   4. order_params         — vector literal for ANN sort (ORDER BY clause)
    #   5. limit, offset        — pagination (LIMIT / OFFSET)
    sql = f"""
        SELECT {col_list}{select_extra_sql}
        FROM   recipes r
        {join_sql}
        {where_sql}
        ORDER  BY {order_sql}
        LIMIT  %s
        OFFSET %s
    """
    all_params = select_extra_params + join_params + where_params + order_params + [limit, offset]

    cur = await conn.execute(sql, all_params)
    rows = await cur.fetchall()
    return rows


# ── GET /api/recipes/{recipe_id} ─────────────────────────────────────────────

@router.get("/{recipe_id}", response_model=RecipeDetail)
async def get_recipe(
    recipe_id: int,
    db_ctx: Annotated[DbCtx, Depends(get_db)],
):
    conn, role, _ = db_ctx
    col_list = _GUEST_COLS if role == "guest" else _FULL_COLS

    cur = await conn.execute(
        f"SELECT {col_list} FROM recipes r WHERE r.recipe_id = %s",
        [recipe_id],
    )
    row = await cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Recipe not found")

    # Steps (all roles can read steps for recipes they can see, via RLS)
    cur = await conn.execute(
        "SELECT step_number, instruction "
        "FROM recipe_steps WHERE recipe_id = %s ORDER BY step_number",
        [recipe_id],
    )
    steps = await cur.fetchall()

    # Ingredients
    cur = await conn.execute(
        "SELECT i.ingredient_name "
        "FROM recipe_ingredients ri "
        "JOIN ingredients i ON i.ingredient_id = ri.ingredient_id "
        "WHERE ri.recipe_id = %s ORDER BY i.ingredient_name",
        [recipe_id],
    )
    ingr_rows = await cur.fetchall()

    # Tags
    cur = await conn.execute(
        "SELECT t.tag_name "
        "FROM recipe_tags rt "
        "JOIN tags t ON t.tag_id = rt.tag_id "
        "WHERE rt.recipe_id = %s ORDER BY t.tag_name",
        [recipe_id],
    )
    tag_rows = await cur.fetchall()

    return {
        **row,
        "steps": steps,
        "ingredients": [r["ingredient_name"] for r in ingr_rows],
        "tags": [r["tag_name"] for r in tag_rows],
    }


# ── POST /api/recipes ─────────────────────────────────────────────────────────

@router.post("/", response_model=RecipeCreated, status_code=201)
async def create_recipe(
    body: RecipeCreate,
    db_ctx: Annotated[DbCtx, Depends(get_db)],
):
    conn, role, user_id = db_ctx

    if role not in ("creator", "admin"):
        raise HTTPException(status_code=403, detail="Only creators and admins may create recipes")
    if not user_id:
        raise HTTPException(status_code=401, detail="X-User-Id required")

    # Insert recipe (RLS policy recipes_creator_insert checks author_id == app.user_id)
    cur = await conn.execute(
        """
        INSERT INTO recipes (author_id, title, description, minutes, calories, visibility)
        VALUES (%s, %s, %s, %s, %s, %s)
        RETURNING recipe_id, visibility
        """,
        [int(user_id), body.title, body.description,
         body.minutes, body.calories, body.visibility],
    )
    row = await cur.fetchone()
    recipe_id = row["recipe_id"]

    # Insert steps
    for i, instruction in enumerate(body.steps, start=1):
        await conn.execute(
            "INSERT INTO recipe_steps (recipe_id, step_number, instruction) "
            "VALUES (%s, %s, %s)",
            [recipe_id, i, instruction],
        )

    # Resolve and insert ingredients by name
    for name in body.ingredient_names:
        cur2 = await conn.execute(
            "SELECT ingredient_id FROM ingredients WHERE ingredient_name = %s",
            [name.lower().strip()],
        )
        ingr = await cur2.fetchone()
        if ingr:
            await conn.execute(
                "INSERT INTO recipe_ingredients (recipe_id, ingredient_id) "
                "VALUES (%s, %s) ON CONFLICT DO NOTHING",
                [recipe_id, ingr["ingredient_id"]],
            )

    return {"recipe_id": recipe_id, "visibility": row["visibility"]}
