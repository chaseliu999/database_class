# Smart Culinary Recipe & Diet Recommendation System

Full-stack demo: PostgreSQL 18 (RLS + pgvector + Apache AGE) → FastAPI → React.

---

## Quick Start (3 terminals)

### Prerequisites
```bash
# PostgreSQL 18 (Homebrew)
brew install postgresql@18 pgvector
brew services start postgresql@18

# Python 3.11+
pip3 install psycopg[binary,pool] psycopg2-binary fastapi uvicorn[standard] \
             sentence-transformers pydantic pytest httpx

# Node 18+  (for the frontend)
```

---

### Dataset

The ingestion script requires the **Food.com Recipes and Interactions** dataset from Kaggle:

> https://www.kaggle.com/datasets/shuyangli94/food-com-recipes-and-user-interactions

Download and place `RAW_recipes.csv` at:

```
culinary_project_submission/
└── archive (1)/
    └── RAW_recipes.csv
```

Alternatively, set the `CSV_PATH` environment variable to point to the file directly:

```bash
export CSV_PATH=/path/to/RAW_recipes.csv
```

---

### Terminal 1 — Seed the database (first time only)

```bash
cd culinary_project_submission

# 1. Ingest 130k recipes
python3 scripts/ingest_raw.py --limit 130000

# 2. Generate embeddings (all-MiniLM-L6-v2 → 384-dim HNSW index)
python3 scripts/build_embeddings.py --device cpu

# 3. Build the Apache AGE property graph
python3 scripts/build_graph.py
```

---

### Terminal 1 — FastAPI backend

```bash
cd culinary_project_submission
uvicorn backend.main:app --reload --port 8000
# → http://localhost:8000/docs   (OpenAPI / Swagger UI)
```

### Terminal 2 — React frontend

```bash
cd culinary_project_submission/frontend
npm install      # first time only
npm run dev
# → http://localhost:5173
```

### Terminal 3 — Run the test suite (optional)

```bash
cd culinary_project_submission
python3 -m pytest tests/test_api.py -v
# 32 tests covering all 4 roles + RLS/vector/AGE
```

---

## Dataset Attributes

Source: [Food.com Recipes and Interactions](https://www.kaggle.com/datasets/shuyangli94/food-com-recipes-and-user-interactions) — `RAW_recipes.csv`

| CSV Column | Type | Description | Maps to |
|------------|------|-------------|---------|
| `id` | integer | Unique recipe identifier from Food.com | `recipes.recipe_id` |
| `name` | string | Recipe title | `recipes.title` |
| `contributor_id` | integer | Author's Food.com user ID | used to generate `users.user_id` |
| `submitted` | date | Date recipe was submitted | `recipes.created_at` |
| `minutes` | integer | Total preparation + cooking time in minutes | `recipes.minutes` |
| `description` | string | Author-written description | `recipes.description` |
| `ingredients` | JSON list | Ingredient names as a Python-formatted list | `ingredients` + `recipe_ingredients` tables |
| `steps` | JSON list | Ordered preparation steps | `recipe_steps` table |
| `tags` | JSON list | Community tags (e.g. "60-minutes-or-less", "vegetarian") | `tags` + `recipe_tags` tables |
| `nutrition` | JSON list | `[calories, total_fat_pdv, sugar_pdv, sodium_pdv, protein_pdv, saturated_fat_pdv, carbohydrates_pdv]` — all as % daily value | `recipes` nutrition columns |

Visibility (`public` / `private` / `draft`) is not in the original dataset. It is assigned deterministically during ingestion by `idx % 20`: rows 0–7 → public (40%), rows 8–18 → private (55%), row 19 → draft (5%).

---

## Database Extensions

| Extension | Version | Purpose |
|-----------|---------|---------|
| **pgvector** | 0.8.7 | Adds the `vector` column type and HNSW / IVFFlat indexes for approximate nearest-neighbor search. Used to store 384-dimensional recipe embeddings and run cosine similarity queries at search time. |
| **Apache AGE** | 1.8.0 | Adds a property graph layer on top of PostgreSQL. Used to store ingredient co-occurrence and substitution relationships and query them with Cypher. |

### Installation (Homebrew / macOS)

```bash
# pgvector is available as a Homebrew formula
brew install pgvector

# Apache AGE must be built from source or installed via a compatible tap.
# Confirm both are present before running build scripts:
python3 scripts/verify_extensions.py
```

### Schema file

`schema.sql` contains the full relational schema including tables, constraints, indexes, RLS policies, and column-level grants. The `embedding vector(384)` column and HNSW index are appended at the end — they are created by `build_embeddings.py` at ingestion time but are included in the schema file for reference.

---

## Architecture

```
┌─────────────────────────────────────────────┐
│  React + Vite + Tailwind CSS (port 5173)    │
│  Role switcher → X-Role / X-User-Id headers │
└───────────────┬─────────────────────────────┘
                │ /api/* (Vite proxy)
┌───────────────▼─────────────────────────────┐
│  FastAPI + psycopg3 (port 8000)             │
│  Per-request: BEGIN; SET LOCAL ROLE …;      │
│               SET LOCAL app.user_id = …;    │
│  Endpoints: /api/recipes/search             │
│             /api/recipes/{id}               │
│             /api/recipes/ (POST)            │
│             /api/favorites/{id} (POST)      │
│             /api/ingredients/{name}/substitutes │
└───────────────┬─────────────────────────────┘
                │ psycopg3 pool  │  psycopg2 (AGE)
┌───────────────▼─────────────────────────────┐
│  PostgreSQL 18 (port 5432) — culinary DB    │
│  ├─ 8 relational tables + RLS policies      │
│  ├─ pgvector 0.8.7: embedding vector(384)   │
│  │   HNSW index (m=16, ef_construction=64)  │
│  └─ Apache AGE 1.8.0: culinary_graph        │
│      :Ingredient  :Recipe                   │
│      :CO_OCCURS   :USES  :SUBSTITUTES_FOR   │
└─────────────────────────────────────────────┘
```

---

## Row-Level Security Roles

| Role              | PG Role            | Sees                              |
|-------------------|--------------------|-----------------------------------|
| Guest             | culinary_guest     | Public recipes · 7 columns only   |
| Member (id=99998) | culinary_member    | Public recipes · all columns      |
| Creator (id=1)    | culinary_creator   | Public + own private/draft        |
| Admin (id=99999)  | culinary_admin     | ALL recipes (USING true)          |

The frontend **Role Switcher bar** injects `X-Role` / `X-User-Id` headers.
FastAPI opens a transaction and runs `SET LOCAL ROLE culinary_{role}` +
`SELECT set_config('app.user_id', …, true)` so PostgreSQL enforces RLS on
every query. Settings revert automatically at transaction end — zero pool leakage.

---

## Demo Walkthrough

1. **Guest** — search returns only public recipes with restricted columns (no nutrition, no author_id).
2. **Member** — same query returns full columns + semantic similarity scores (pgvector).
3. **Creator** — pantry search + create a draft recipe; switch back to Guest to confirm it's invisible.
4. **Admin** — search shows ALL visibilities (public / private / draft).
5. **Ingredient Explorer** — click any ingredient in a recipe detail to trigger the Apache AGE Cypher query and see co-occurrence / substitute graph data.

---

## Key Files

```
culinary_project_submission/
├── scripts/
│   ├── ingest_raw.py          ETL: 130k recipes → 8 PG tables
│   ├── build_embeddings.py    all-MiniLM-L6-v2 → pgvector HNSW
│   ├── build_graph.py         AGE culinary_graph (vertices + edges)
│   └── verify_extensions.py   smoke-tests for pgvector + AGE
├── backend/
│   ├── main.py                FastAPI app + lifespan (pool)
│   ├── db.py                  AsyncConnectionPool + get_db dependency
│   ├── embedder.py            Lazy SentenceTransformer singleton
│   └── routers/
│       ├── recipes.py         search / detail / create
│       ├── ingredients.py     AGE substitutes
│       └── favorites.py       add / list favorites
├── frontend/
│   ├── vite.config.js         proxy /api → :8000
│   └── src/
│       ├── App.jsx            root state (role, overlays)
│       ├── api.js             fetch wrapper (injects role headers)
│       └── components/
│           ├── RoleSwitcher.jsx
│           ├── SearchPanel.jsx     hybrid search + result grid
│           ├── RecipeCard.jsx      match_count / similarity badges
│           ├── RecipeModal.jsx     steps · ingredients · nutrition (role-aware)
│           ├── IngredientExplorer.jsx  AGE CO_OCCURS / SUBSTITUTES_FOR
│           └── CreatorStudio.jsx   POST /api/recipes with RLS proof panel
└── tests/
    ├── conftest.py            seed test users + TestClient fixture
    └── test_api.py            32 tests · all 4 roles
```
