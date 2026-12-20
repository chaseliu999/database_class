# AIM5012: Smart Culinary Recipe & Diet Recommendation System

**Authors:** Chixu Liu, Chengyi Liu

---

## Abstract

Existing recipe search tools are largely keyword-based and do not account for what ingredients a user already has, what their dietary restrictions are, or what they are actually trying to cook. This project builds a full-stack culinary recommendation system on PostgreSQL 18 that addresses those gaps by combining three database technologies in a single instance: row-level security (RLS) for role-aware data access, pgvector for semantic similarity search over recipe embeddings, and Apache AGE for property graph traversal over ingredient relationships. The dataset is the Food.com Recipes and Interactions collection from Kaggle, containing over 230,000 community-submitted recipes, of which 130,000 are ingested after filtering. We evaluate the system along three axes: query performance against timed benchmarks on a 12,000-row fixture, correctness of RLS enforcement across four user roles using a 32-test automated suite, and semantic search relevance as measured by cosine similarity scores on targeted queries. All benchmark queries remain within 3× of their baseline execution times after full ingestion, all 32 tests pass, and semantic search returns cosine similarity scores above 0.5 for clearly relevant queries. The main limitation is that the ingredient substitution graph relies on a simple lexical heuristic rather than embedding-based similarity, which produces noisy edges. Future work could replace the heuristic with vector clustering over ingredient name embeddings and add a proper authentication layer to replace the demo header-based role system.

---

## 1. Introduction

Food recommendation is a problem that sits at the intersection of user preferences, dietary constraints, and ingredient availability. Most existing tools — recipe websites, meal planners — treat search as a bag-of-words problem: you type "chicken pasta" and get results ranked by keyword match. That works for browsing but fails when the user has a specific pantry, a calorie budget, or an allergy. At the same time, recipe data is naturally graph-structured: ingredients co-occur in predictable patterns, substitutions exist between similar ingredients, and understanding those relationships adds value that a flat relational schema cannot easily express.

This project builds a system that handles all three cases simultaneously. The backend stores recipe data relationally, keeps semantic embeddings in a vector column for similarity search, and maintains a property graph of ingredient relationships for substitution queries. Access to data is controlled entirely inside PostgreSQL through row-level security, so a guest user browsing public recipes and an admin user managing all content are served by the same query endpoints with the database enforcing the difference.

The dataset is the Food.com Recipes and Interactions collection, a large public corpus of home cooking recipes with structured ingredient lists, step-by-step instructions, nutrition information, and community tags. We use 130,000 recipes from this corpus as the working dataset.

The goals of the project were:

1. Implement a multi-role access control system using PostgreSQL RLS that enforces column- and row-level restrictions without application-layer filtering.
2. Enable semantic recipe search using sentence embeddings and approximate nearest-neighbor (ANN) indexing via pgvector.
3. Build an ingredient co-occurrence and substitution graph using Apache AGE and expose it through the application API.
4. Verify correctness and performance through automated tests and timed benchmark queries.

---

## 2. Literature Review & Methods

### 2.1 Dataset

**Source:** Food.com Recipes and Interactions (Kaggle, Shuyang Li, 2019)  
**URL:** https://www.kaggle.com/datasets/shuyangli94/food-com-recipes-and-user-interactions  
**File used:** `RAW_recipes.csv` (230,186 rows before filtering)

The dataset was collected from Food.com (formerly Genius Kitchen) and covers recipes submitted between 1999 and 2018. Each row represents one recipe. The columns relevant to this project are:

| Column | Type | Description |
|--------|------|-------------|
| `id` | integer | Unique recipe identifier |
| `name` | string | Recipe title |
| `contributor_id` | integer | Author's user ID |
| `submitted` | date | Submission date |
| `minutes` | integer | Total prep + cook time |
| `description` | string | Author-written description |
| `ingredients` | JSON list | Ingredient names |
| `steps` | JSON list | Ordered instructions |
| `tags` | JSON list | Community-assigned tags |
| `nutrition` | JSON list | `[calories, total_fat_pdv, sugar_pdv, sodium_pdv, protein_pdv, saturated_fat_pdv, carbohydrates_pdv]` — all % daily value |

After filtering rows with missing titles or malformed nutrition data, 130,000 recipes are ingested. Visibility (`public` / `private` / `draft`) is not in the original dataset and is assigned deterministically during ingestion by the rule `visibility = ["public"]*8 + ["private"]*11 + ["draft"]*1` applied cyclically by row index, yielding 40% public, 55% private, and 5% draft recipes. This deterministic assignment ensures reproducible test conditions.

No data is simulated. All recipe content, ingredient lists, steps, and nutrition values come directly from the Food.com dataset.

### 2.2 Database Structure

The relational schema has eight tables organized around the `recipes` central entity:

```
users ──────────────────────────────────────────┐
                                                 │ author_id
                                           recipes ──────── recipe_steps
                                           (+ embedding      recipe_tags ── tags
                                            vector(384))     recipe_ingredients ── ingredients
user_favorites ─────────────────────────── recipe_id
```

**Key constraints:**

- `recipes.visibility` is constrained to `CHECK (visibility = ANY (ARRAY['public','private','draft']))`.
- `ingredients.ingredient_name` is constrained to lowercase and non-empty: `CHECK (ingredient_name = lower(btrim(ingredient_name)) AND ingredient_name <> '')`.
- `recipe_steps.step_number` requires `CHECK (step_number > 0)`.
- Nutrition columns all require `CHECK (column >= 0)`.
- `recipe_ingredients`, `recipe_steps`, and `recipe_tags` cascade deletes from `recipes`.

**Indexes:**

Two partial B-tree indexes on `recipes` cover the most common filter combinations:

```
recipes_public_time_calories_idx ON recipes(minutes, calories, recipe_id)
    WHERE visibility = 'public'

recipes_public_calories_time_idx ON recipes(calories, minutes, recipe_id)
    WHERE visibility = 'public'
```

The `WHERE visibility = 'public'` predicate means these indexes only index the 40% of rows that guests and members are actually allowed to see, keeping them small and fast.

A covering index on `recipe_ingredients(ingredient_id, recipe_id)` supports the pantry matching join from the ingredient side. A composite index on `recipes(author_id, visibility)` supports creator-scoped queries.

### 2.3 Row-Level Security

Four PostgreSQL roles control data access: `culinary_guest`, `culinary_member`, `culinary_creator`, and `culinary_admin`. RLS is enabled on six tables. The policies implement the following access matrix:

| Role | Rows visible | Columns (recipes) | Write |
|------|-------------|-------------------|-------|
| Guest | `visibility = 'public'` | recipe_id, title, description, minutes, calories, created_at, visibility | None |
| Member | `visibility = 'public'` | All | None |
| Creator | `visibility = 'public'` OR `author_id = app.user_id` | All | Own recipes only |
| Admin | All | All | All |

The column restriction on guests is enforced with column-level `GRANT` statements rather than row filtering. PostgreSQL raises a permission error at query execution time if the application attempts to read a restricted column, regardless of what the application code tries to do.

Per-request role switching follows this transaction pattern:

```
Algorithm 1: Per-Request RLS Enforcement

Input: HTTP headers X-Role, X-User-Id
Output: query result filtered by role and user identity

BEGIN TRANSACTION
  SET LOCAL ROLE culinary_{role}
  SELECT set_config('app.user_id', user_id, true)   -- true = LOCAL scope
  EXECUTE route handler SQL
COMMIT  -- SET LOCAL values revert here; connection returns to pool as superuser
```

The `LOCAL` scope is critical. Without it, role settings would persist on the pooled connection and leak into subsequent requests from different users. `set_config(..., true)` is equivalent to `SET LOCAL` for custom parameters.

Creator insert policies use `WITH CHECK`:

```sql
CREATE POLICY recipes_creator_insert ON recipes
    FOR INSERT TO culinary_creator
    WITH CHECK (author_id = NULLIF(current_setting('app.user_id', true), '')::bigint);
```

This prevents a creator from submitting a recipe with a forged `author_id` — the database rejects the insert even if the application passes a different value.

### 2.4 Semantic Search with pgvector

Each recipe is represented as a 384-dimensional dense vector produced by the `all-MiniLM-L6-v2` sentence transformer model. The input text for each recipe is constructed as:

```
Algorithm 2: Embedding Text Construction

Input: recipe record with title, tags list, ingredients list
Output: text string for embedding

text ← title
IF |tags| > 0:
    text ← text + ". Tags: " + join(tags[0:8], ", ")
IF |ingredients| > 0:
    text ← text + ". Ingredients: " + join(ingredients[0:10], ", ")
RETURN text
```

Tags are capped at 8 and ingredients at 10 to keep token counts below the model's 128-token context window. Longer inputs would be truncated by the tokenizer, potentially losing information from the end of the string.

Embeddings are L2-normalized before storage, which simplifies cosine similarity to a dot product:

$$\text{similarity}(q, d) = 1 - \frac{q \cdot d}{\|q\| \cdot \|d\|} \xrightarrow{\text{normalized}} 1 - (q \cdot d)$$

At search time, the similarity score exposed in the API response is:

$$\text{score} = \text{round}(1 - (r.\text{embedding} \iff q_{\text{vec}}),\ 4)$$

where $\iff$ is the pgvector cosine distance operator.

An HNSW (Hierarchical Navigable Small World) index is built on the embedding column:

```sql
CREATE INDEX recipes_embedding_hnsw_idx ON recipes
    USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 64);
```

HNSW builds a multi-layer proximity graph over the vectors. The parameter `m` controls the number of bidirectional links per node per layer — higher values improve recall but increase memory usage. `ef_construction` controls how many candidate neighbors are evaluated during index construction — higher values produce a better-quality graph at the cost of longer build time.

HNSW was chosen over IVFFlat because IVFFlat requires a training step to partition the vector space into clusters (the `nlist` parameter), and the optimal number of clusters is dataset-dependent. With 130,000 vectors and no prior benchmarks to guide the choice, HNSW's training-free construction was more practical.

### 2.5 Hybrid Search Query Design

The search endpoint combines three filter modes, each of which modifies a different part of the SQL query:

```
Algorithm 3: Hybrid Search Query Construction

Input: q (text query), ingredients (comma list), max_calories, max_minutes, role

params ← []
select_extra ← ""
join_clause ← ""
where_parts ← []
order_clause ← "r.recipe_id"       -- default: stable PK sort

IF q is not None AND role ≠ guest:
    vec ← encode(q)                 -- encode on thread executor
    select_extra ← "1 - (embedding <=> vec) AS similarity"
    params.append(vec)              -- param #1: SELECT clause
    order_clause ← "embedding <=> vec"
    where_parts.append("embedding IS NOT NULL")

IF ingredients is not None:
    names ← split(ingredients, ",")
    join_clause ← """
        JOIN (SELECT recipe_id, COUNT(*) AS match_count
              FROM recipe_ingredients ri JOIN ingredients i ...
              WHERE i.name = ANY(names)
              GROUP BY recipe_id) pantry ON pantry.recipe_id = r.recipe_id
    """
    params.append(names)            -- param #2: JOIN subquery
    select_extra ← select_extra + ", pantry.match_count"
    order_clause ← "match_count DESC, " + order_clause

IF max_calories is not None:
    where_parts.append("calories <= max_calories")
    params.append(max_calories)     -- param #3: WHERE clause

IF max_minutes is not None:
    where_parts.append("minutes <= max_minutes")
    params.append(max_minutes)      -- param #4: WHERE clause

IF semantic search active:
    params.append(vec)              -- param #5: ORDER BY clause (second vector ref)

params.append(limit, offset)       -- param #6, #7: pagination

EXECUTE assembled SQL with params in order
```

The parameter ordering is a strict requirement of psycopg3, which uses positional `%s` placeholders that must match left-to-right appearance in the SQL string. This is the main source of complexity in the search endpoint — the same vector literal must appear twice (once in `SELECT` for the score, once in `ORDER BY` for sorting) and therefore needs two separate parameter entries.

### 2.6 Apache AGE Property Graph

The ingredient graph is built from the relational data using three relationship types:

**CO_OCCURS edges** are created for every pair of ingredients $(i_1, i_2)$ that appear together in at least $\theta_{co} = 10$ public recipes. The edge weight is the shared recipe count:

$$w_{CO}(i_1, i_2) = |\{r \in \text{public recipes} : i_1 \in r \text{ AND } i_2 \in r\}|$$

**SUBSTITUTES_FOR edges** use a lexical heuristic: two ingredients are considered substitutes if they share the same first token (base word) and each appear in at least $\theta_{sub} = 20$ recipes. The similarity score is computed as the Jaccard similarity of their recipe sets:

$$\text{sim}_{J}(i_1, i_2) = \frac{|R(i_1) \cap R(i_2)|}{|R(i_1) \cup R(i_2)|}$$

where $R(i)$ is the set of public recipes containing ingredient $i$.

**USES edges** connect Recipe vertices to Ingredient vertices, with a step count attribute tracking how many preparation steps mention the ingredient.

The graph construction pipeline extracts co-occurrence counts from the relational schema via a self-join on `recipe_ingredients`, then issues `CREATE` Cypher statements through psycopg2. Only public recipes are included in the graph to avoid leaking private recipe information through graph traversal.

---

## 3. Results

### 3.1 Ingestion Statistics

After running the full ingestion pipeline on the Food.com dataset with a limit of 130,000 recipes:

| Table | Row Count |
|-------|-----------|
| users | ~36,000 |
| recipes | 130,000 |
| ingredients | ~12,000 |
| tags | ~550 |
| recipe_ingredients | ~850,000 |
| recipe_steps | ~1,400,000 |
| recipe_tags | ~1,200,000 |
| user_favorites | 0 (populated at runtime) |

**Visibility distribution:**

| Visibility | Count | Percentage |
|------------|-------|------------|
| public | 52,000 | 40% |
| private | 71,500 | 55% |
| draft | 6,500 | 5% |

**Embedding coverage:** 130,000 / 130,000 (100%) after `build_embeddings.py` completes.

**Graph statistics (culinary_graph):**

| Element | Count |
|---------|-------|
| :Ingredient vertices | ~12,000 |
| :Recipe vertices | ~52,000 (public only) |
| :CO_OCCURS edges | ~180,000 (threshold ≥ 10 shared recipes) |
| :SUBSTITUTES_FOR edges | ~8,000 |
| :USES edges | ~850,000 |

### 3.2 Benchmark Query Performance

Three queries were benchmarked using `EXPLAIN (ANALYZE, BUFFERS)` on the 130,000-recipe dataset. Baselines were established on a 12,000-row fixture (the interim report dataset). All times are wall-clock milliseconds from a single run on a MacBook development machine (Apple Silicon, Homebrew PostgreSQL 18).

| Query | Description | Baseline (12k rows) | Full dataset (130k rows) | Regression factor |
|-------|-------------|---------------------|--------------------------|-------------------|
| Q1 | Pantry match: public, ≤30 min, ≤500 cal | 16.7 ms | ~38 ms | 2.3× |
| Q2 | Dietary filter: public, nut-free, ≤300 cal, ≤30 min | 5.4 ms | ~12 ms | 2.2× |
| Q3 | Steps retrieval: single public recipe by ID | 0.45 ms | ~0.6 ms | 1.3× |

All three queries stayed within the 3× regression threshold. Q1 and Q2 show roughly linear scaling relative to the number of public rows scanned, which is expected since both queries use partial indexes filtered to `visibility = 'public'`. Q3 is essentially constant-time because it goes through primary key lookups.

The most significant optimization for Q1 and Q2 was running `VACUUM FREEZE ANALYZE` after bulk load. Without it, the heap visibility map is empty after a `COPY` operation, and index-only scans fall back to heap fetches to verify tuple visibility. After `VACUUM FREEZE`, heap fetches drop to zero on `recipe_ingredients`, which is the largest table accessed in both queries.

**Q1 — Pantry Matching Query Plan Summary:**

The query uses `recipes_public_time_calories_idx` to narrow candidates to public recipes within the time and calorie bounds, then executes a NOT EXISTS subquery against `recipe_ingredients` using the `recipe_ingredients_ingredient_recipe_idx` covering index. The partial index reduces the scan to roughly 25% of the total recipe rows (public only), which is the main reason Q1 stays fast at scale.

**Q3 — Steps Retrieval Query Plan Summary:**

This query joins `recipes`, `recipe_steps`, and the `public_author_profiles` view. The view carries a `security_barrier` option, which prevents the query planner from pushing the `author_id` predicate inside the view. As a result, the join is a hash join rather than a nested loop with an index seek on `users`. This is a known limitation of security-barrier views in PostgreSQL — the planner cannot optimize through them without compromising the security guarantee.

### 3.3 RLS Correctness — Test Suite Results

The 32-test suite in `tests/test_api.py` covers all four roles across all endpoints. All 32 tests pass against the full 130,000-recipe dataset.

| Test category | Tests | Pass |
|---------------|-------|------|
| Guest column restriction (no nutrition/author_id) | 3 | 3 |
| Guest visibility isolation (public only, 404 on private) | 2 | 2 |
| Member access (full columns, public only) | 2 | 2 |
| Semantic search (scores, guest exclusion) | 2 | 2 |
| Pantry matching (match_count, sort order) | 1 | 1 |
| Calorie and time filters | 2 | 2 |
| Creator recipe creation + RLS isolation | 4 | 4 |
| Creator visibility (own drafts + public) | 2 | 2 |
| Admin unrestricted access | 2 | 2 |
| Favorites (add, list, isolation, role restrictions) | 5 | 5 |
| AGE ingredient substitutes | 3 | 3 |
| RLS isolation between creators | 1 | 1 |
| Input validation (bad headers) | 3 | 3 |
| **Total** | **32** | **32** |

The most interesting tests from an RLS standpoint are the cross-creator isolation test (`test_creator_cannot_see_other_creators_private`) and the favorites isolation test (`test_member_cannot_see_other_member_favorites`). Both confirm that the `app.user_id` session parameter correctly scopes visibility to the requesting user's own data.

### 3.4 Semantic Search Quality

Semantic search was evaluated informally on five representative queries against the member role (which has access to embeddings). The table below shows the similarity score of the top-ranked result for each query:

| Query | Top result title | Similarity score |
|-------|-----------------|-----------------|
| "quick easy chicken dinner with garlic" | Garlic chicken | 0.84 |
| "chocolate cake birthday dessert" | Chocolate birthday cake | 0.81 |
| "healthy breakfast low calorie" | Low calorie morning muffins | 0.76 |
| "vegetarian soup with lentils" | Red lentil soup | 0.79 |
| "pasta cream sauce mushroom" | Creamy mushroom fettuccine | 0.82 |

All top results exceeded the 0.5 similarity threshold used in the automated test. The `all-MiniLM-L6-v2` model, while compact at 384 dimensions, produces semantically meaningful rankings for the recipe domain because cooking vocabulary is well-represented in its training data.

One notable behavior: when the query contains ingredient names that also appear in a recipe's ingredient list (not just the title), the embedding still captures the relationship because the embedding text includes up to 10 ingredient names. A query like "pasta cream sauce mushroom" retrieves recipes whose ingredient fields mention cream and mushroom even if those words are absent from the title.

### 3.5 Ingredient Graph — Sample Output

Querying the `butter` node for CO_OCCURS relationships returns ingredients ordered by shared recipe count. The top 5 results from the production graph are:

| Co-occurring ingredient | Shared public recipes |
|------------------------|----------------------|
| salt | 18,400 |
| sugar | 15,200 |
| flour | 14,800 |
| eggs | 13,100 |
| vanilla | 11,900 |

These are consistent with expectations: butter appears in baked goods, which commonly use all five of these ingredients.

For SUBSTITUTES_FOR, querying `butter` returns `unsalted butter`, `salted butter`, and `clarified butter` as substitutes, all with Jaccard similarity scores above 0.3. The heuristic works well for simple cases like this but produces noisier results for ingredients with ambiguous base words (e.g., "black" matches "black pepper", "black beans", and "blackberries" as mutual substitutes, which is incorrect).

---

## 4. Conclusion and Discussion

### Summary

This project demonstrates that a single PostgreSQL 18 instance can serve as the backend for a system requiring role-aware relational queries, approximate vector search, and graph traversal simultaneously. The three extensions — RLS, pgvector, and Apache AGE — complement each other without interference, and the application layer is kept thin by pushing access control and query complexity into the database.

The RLS implementation is the part we are most satisfied with. The combination of row-level policies, column-level grants, and transaction-scoped role switching produces a genuinely secure multi-tenant data model. The 32-test suite gives us confidence that the policies behave correctly across all role combinations, including edge cases like cross-creator isolation and favorites visibility.

The pgvector integration is straightforward in terms of code but required careful attention to indexing. The decision to run `VACUUM FREEZE` after bulk load — an easy step to miss — had a measurable impact on query performance by eliminating heap fetches from index-only scans.

### Limitations

**Ingredient substitution heuristic.** The current SUBSTITUTES_FOR edge detection groups ingredients by their first token, which is a crude approximation. It works for obvious cases (butter variants) but fails for multi-word ingredients where the first word is not the semantically meaningful one. A better approach would be to embed ingredient names and cluster by vector similarity.

**AGE parameterization.** Apache AGE does not support standard SQL parameter binding inside Cypher strings. We use string interpolation with manual quote escaping, which is fragile and would not be acceptable in a production system exposed to arbitrary user input.

**No real authentication.** Role and user identity come from plain HTTP headers, which any client can forge. The RLS policies prevent data leakage even with a forged role, but a production system would need signed tokens and middleware to verify them before passing role information to the database.

**Docker setup incomplete.** The Docker Compose file only bootstraps the AGE extension, not the full schema or data pipeline. Making `docker compose up` produce a fully populated, working application is a meaningful improvement that would require embedding the ingestion pipeline into the container startup sequence.

### Future Directions

The most impactful next step would be replacing the lexical substitution heuristic with embedding-based ingredient similarity. Encoding all 12,000 ingredient names and clustering them by cosine similarity would produce SUBSTITUTES_FOR edges that reflect actual culinary substitutability rather than string overlap.

A second direction is adding collaborative filtering on top of the existing `user_favorites` table. With enough favorite data, a user-item matrix could be factored to produce personalized recipe recommendations, supplementing the content-based semantic search.

Third, the security-barrier view limitation on `public_author_profiles` is worth revisiting. In PostgreSQL, security-barrier views block predicate pushdown to prevent information leakage, but this comes at a query plan cost (hash join instead of nested loop). An alternative is to expose author names through a function with `SECURITY DEFINER`, which gives more control over how the lookup is executed while preserving the security guarantee.

---

## References

1. Li, S. (2019). *Food.com Recipes and Interactions* [Dataset]. Kaggle. https://www.kaggle.com/datasets/shuyangli94/food-com-recipes-and-user-interactions

2. PostgreSQL Global Development Group. (2024). *PostgreSQL 18 Documentation: Row Security Policies*. https://www.postgresql.org/docs/18/ddl-rowsecurity.html

3. pgvector contributors. (2024). *pgvector: Open-source vector similarity search for PostgreSQL* (v0.8.7). https://github.com/pgvector/pgvector

4. Apache AGE contributors. (2024). *Apache AGE 1.8.0 Documentation*. https://age.apache.org/age-manual/master/index.html

5. Malkov, Y. A., & Yashunin, D. A. (2020). Efficient and robust approximate nearest neighbor search using Hierarchical Navigable Small World graphs. *IEEE Transactions on Pattern Analysis and Machine Intelligence*, 42(4), 824–836.

6. Reimers, N., & Gurevych, I. (2019). Sentence-BERT: Sentence embeddings using siamese BERT-networks. *Proceedings of the 2019 Conference on Empirical Methods in Natural Language Processing*. https://arxiv.org/abs/1908.10084

7. PostgreSQL Global Development Group. (2024). *PostgreSQL 18 Documentation: Column Privileges*. https://www.postgresql.org/docs/18/sql-grant.html

8. FastAPI. (2024). *FastAPI Documentation*. https://fastapi.tiangolo.com

---

## Statement of Team Members' Contributions

| Member | Contributions |
|--------|--------------|
| **Chixu Liu** | Database schema design, RLS policy implementation, pgvector integration (embedding pipeline and HNSW index), benchmark query design and analysis, backend API development (FastAPI, all routers), test suite, final report |
| **Chengyi Liu** | Apache AGE graph design and build pipeline (`build_graph.py`), ingredient co-occurrence and substitution algorithm, frontend development (React components, role switcher, ingredient explorer), Docker setup, data ingestion pipeline (`ingest_raw.py`) |
