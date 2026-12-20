# Final Report: Smart Culinary Recipe & Diet Recommendation System

**Course:** Database Systems  
**Repository:** https://github.com/chaseliu999/database_class

---

## 1. What I Built

The project is a recipe search and recommendation web app backed by PostgreSQL 18. The core idea was to put as much of the data logic as possible inside the database itself — access control, vector search, and graph queries — rather than handling it in application code.

The dataset is the Food.com Recipes and Interactions dataset from Kaggle (~230k recipes). I ended up ingesting 130,000 of them after filtering out rows with missing titles or malformed nutrition data. The app has a FastAPI backend and a React frontend, and the three main database features it exercises are row-level security (RLS), pgvector for semantic search, and Apache AGE for ingredient graph queries.

---

## 2. Schema and Data Model

### Tables

Eight tables in total:

- `recipes` — the main table. Stores title, description, prep time, seven nutrition fields (calories, total fat, sugar, sodium, protein, saturated fat, carbohydrates, all as percent daily value), a `created_at` date, and a `visibility` column that is one of `public`, `private`, or `draft`.
- `users` — display name and role (member, creator, or admin).
- `ingredients` — normalized ingredient names with an `is_nut` boolean and an `allergen_reviewed` flag. The check constraint enforces that `is_nut` must be non-null if `allergen_reviewed` is true.
- `tags` — a flat list of tag strings, stored lowercase.
- `recipe_ingredients`, `recipe_steps`, `recipe_tags` — join/child tables. All three cascade deletes from recipes.
- `user_favorites` — saves a (user_id, recipe_id) pair with a timestamp.

There is also a `public_author_profiles` view that exposes only `user_id` and `display_name` for creators and admins. It uses the `security_barrier` option, which keeps the query planner from pushing outer predicates through the view filter — relevant because without it, a crafty query could potentially extract user rows that the view is meant to hide.

### Indexes

A few worth calling out:

The two partial indexes on `recipes` — one ordered by `(calories, minutes)` and one by `(minutes, calories)` — are both filtered to `visibility = 'public'`. They make the common case of browsing public recipes with time and calorie bounds fast without touching private or draft rows at all.

After running `ingest_raw.py` I noticed that index-only scans on `recipe_ingredients` were falling back to heap fetches. The fix was running `VACUUM FREEZE` on that table after bulk load, which populates the visibility map and brings heap fetches down to zero. I added that step to the ingest script so it happens automatically.

### Visibility assignment

During ingestion, visibility is assigned by `idx % 20` rather than randomly. This means the same CSV row always gets the same visibility regardless of how many times you reload the data. The distribution ends up at 40% public, 55% private, 5% draft, which gives enough of each to test all the RLS policies properly. The test file hardcodes specific recipe IDs (PUBLIC_ID = 2923, PRIVATE_ID = 15216), and this deterministic approach is what makes that reliable.

---

## 3. Row-Level Security

This is the part I spent the most time on. There are four PostgreSQL roles: `culinary_guest`, `culinary_member`, `culinary_creator`, and `culinary_admin`. RLS is enabled on six of the eight tables (the join tables and users).

The interesting one is the guest role. Guests are limited to public recipes and also can't see certain columns — `author_id` and all the nutrition columns are withheld. That restriction isn't done by filtering in Python; it's enforced by granting `SELECT` on individual columns rather than the full table. So even if the backend accidentally tried to return those fields, PostgreSQL would reject the query.

For creators, the policies use `current_setting('app.user_id', true)` to compare against the requesting user's ID. The `true` argument means it returns NULL instead of throwing an error if the setting is missing, which is safer. The `WITH CHECK` clause on the creator insert policy means a creator can't insert a recipe attributed to a different author — the database will reject it even if someone manipulates the request.

Each HTTP request runs inside a single transaction. At the start, the backend runs:

```sql
SET LOCAL ROLE culinary_{role};
SELECT set_config('app.user_id', uid, true);
```

Both are LOCAL, meaning they revert when the transaction ends. The connection goes back to the pool as the superuser with no leaked state. I went with this over session-level `SET ROLE` specifically to avoid the pool contamination problem.

---

## 4. pgvector and Semantic Search

The `recipes` table has an `embedding vector(384)` column added by `build_embeddings.py`. Each recipe is encoded as a text string: `"{title}. Tags: {up to 8 tags}. Ingredients: {up to 10 ingredients}"`, then embedded using `all-MiniLM-L6-v2` and stored with L2 normalization.

The HNSW index uses `vector_cosine_ops` with `m=16` and `ef_construction=64`. I went with HNSW over IVFFlat mainly because IVFFlat needs a training step and you have to pick the number of lists upfront. With 130k vectors I wasn't sure what a good number of lists would be, and HNSW doesn't have that problem. Build time was fine.

At search time, the query text gets encoded in Python and passed to PostgreSQL as a vector literal. Similarity is computed inline:

```sql
1 - (r.embedding <=> %s::vector) AS similarity
```

The guest role doesn't have SELECT on the embedding column, so the semantic search branch is skipped entirely for guests. This shows up in the API response as null similarity fields — not an error, just no scores.

---

## 5. Apache AGE Graph

The `culinary_graph` has two vertex labels (`:Ingredient` and `:Recipe`) and three edge labels:

- **CO_OCCURS** between pairs of ingredients that appear together in at least 10 public recipes. The edge weight is the shared recipe count.
- **SUBSTITUTES_FOR** between ingredients that share the same first token ("base word") and each appear in at least 20 recipes. For example, "butter" and "unsalted butter" would get this edge.
- **USES** from Recipe to Ingredient.

The AGE queries run through psycopg2 (not the async psycopg3 pool) because `LOAD 'age'` is session-scoped. Using it with the shared pool would mean every connection in the pool needs the extension loaded, which is awkward to manage in an async context. Opening a fresh synchronous connection per request is simpler and the overhead is negligible for how infrequently these queries run.

The Cypher queries use string interpolation rather than parameterized queries because AGE doesn't support standard parameter binding inside Cypher strings. I escape single quotes in ingredient names before interpolating (`name.replace("'", "\\'")`), which covers the common case. A production system would need stricter input sanitization here.

---

## 6. API

Seven endpoints:

- `GET /api/recipes/search` — the most complex one. Supports a text query (semantic), a comma-separated ingredient list (pantry matching), max calories, and max minutes, all combinable. When ingredients are provided, it joins against a subquery that counts how many pantry items each recipe uses. When a text query is provided and the role is non-guest, it runs the ANN search and includes similarity scores. Both can be active at once.
- `GET /api/recipes/{id}` — returns a recipe with its steps, ingredients, and tags. Returns 404 if RLS makes the row invisible.
- `POST /api/recipes/` — creates a recipe. Returns 403 for guests and members.
- `POST /api/favorites/{id}` and `GET /api/favorites/` — add and list favorites.
- `GET /api/ingredients/{name}/substitutes` — AGE graph query.
- `GET /health` — basic health check.

---

## 7. Frontend

The UI has a role switcher bar at the top that changes which headers get sent with every request. Switching roles immediately affects what the search returns and what fields show up in recipe details — nutrition data disappears for guests, similarity scores appear for members, the creator form becomes accessible for the creator role.

The ingredient explorer is the most visible use of the graph layer. Clicking any ingredient name inside a recipe detail panel fires a request to the substitutes endpoint and shows a panel with co-occurrence counts and name-based substitution candidates. The intent is to show that the graph data is actually integrated into the app rather than just existing in the database.

The creator studio has a small "RLS proof" panel that lets you create a draft recipe and then switch to guest to confirm it's invisible. This was partly for grading purposes and partly because it's an easy way to verify the RLS policies are working end to end without running the test suite.

---

## 8. Tests

The test suite has 32 tests in `tests/test_api.py`. A few categories worth highlighting:

**Column restriction** — checks that guest responses never contain `author_id`, `total_fat_pdv`, `sugar_pdv`, `sodium_pdv`, `protein_pdv`, `saturated_fat_pdv`, or `carbohydrates_pdv`. This is testing the column-level grants rather than row filtering.

**Visibility isolation** — `test_creator_cannot_see_other_creators_private` tries to access a recipe owned by another creator. Even though both are in the creator role, the RLS policy on `recipes_creator_own_read` limits visibility to `author_id = app.user_id`, so the request gets a 404.

**Semantic search** — checks that the similarity score for a relevant query ("quick easy chicken dinner with garlic") is above 0.5 for the top result. This is a soft assertion but it catches cases where embeddings weren't built or the index isn't being used.

**Favorites isolation** — after member 99998 adds a favorite, the test switches to creator ID 1 and confirms their favorites list doesn't contain any entry with `user_id = 99998`. This exercises the `favorites_self_read` policy.

The `conftest.py` seeds the two test users (99998, 99999) using a direct superuser psycopg2 connection that bypasses RLS, then provides a Starlette `TestClient` that triggers the FastAPI lifespan (opening and closing the connection pool).

---

## 9. Benchmark Queries

Three queries were benchmarked with `EXPLAIN (ANALYZE, BUFFERS)`:

**Query 1 — Pantry matching** (public, ≤30 min, ≤500 cal): The partial index `recipes_public_time_calories_idx` on `(minutes, calories, recipe_id)` filters the candidate set before the NOT EXISTS check against `recipe_ingredients`. Without the partial index, this query hits the full table.

**Query 2 — Dietary filter** (public, nut-free, ≤300 cal, ≤30 min): Similar structure, uses `recipes_public_calories_time_idx`. The nut-free filter runs as a NOT EXISTS subquery joining `recipe_ingredients` to `ingredients` on `is_nut IS NULL OR is_nut = true`.

**Query 3 — Steps retrieval** (single recipe by ID): Primary key lookup on `recipes`, primary key scan on `recipe_steps`, and a join to `public_author_profiles`. The `security_barrier` on the view prevents the planner from pushing the author_id predicate inside the view, so this join is a hash join rather than a nested loop with an index seek — something to be aware of if this query ever becomes a bottleneck.

Baselines on the 12,000-row fixture were 16.7 ms, 5.4 ms, and 0.45 ms respectively. All three stayed within 3× of those baselines after full ingestion, which the script verifies automatically.

---

## 10. What I Would Do Differently

A few things I'd change with more time:

The `SUBSTITUTES_FOR` edge detection is very crude — it just groups by the first word of the ingredient name. "Butter" and "unsalted butter" do end up connected, but so do ingredients that share a first word by coincidence. A better approach would be embedding-based similarity between ingredient names, then thresholding.

The AGE queries use string interpolation, which is a known limitation of how AGE handles parameterization. I'd want to find a cleaner way to pass values into Cypher, possibly through a wrapper function that handles escaping more rigorously.

The Docker setup currently only runs the AGE extension bootstrap, not the full schema or ingestion pipeline. Making the Docker Compose setup fully self-contained — where `docker compose up` produces a working application — would make the project much easier to hand off.
