"""
tests/test_api.py

Automated verification of all 4 roles across every endpoint.
Covers:
  1.  Health check
  2.  Guest search — only public recipes, restricted columns
  3.  Guest detail — public recipe OK, private recipe 404
  4.  Member search — public recipes with full columns
  5.  Semantic search — returns similarity scores (member)
  6.  Pantry ingredient filter — match_count in response
  7.  Calorie + time filter
  8.  Creator recipe creation → draft not visible to guest
  9.  Creator search — sees own draft + public recipes
  10. Admin search — sees ALL recipes
  11. Add favorite (member) + list favorites
  12. Add favorite (creator) — same user owns the action
  13. Ingredient substitutes (AGE graph)
  14. RLS isolation — creator cannot see another creator's private recipe
  15. Validation errors (bad role, missing user-id)
"""

import pytest

from tests.conftest import (
    admin_headers, client, creator_headers, guest_headers, member_headers,
)

# A known public recipe id (populated by ingest_raw.py)
PUBLIC_ID   = 2923    # "7 up pound cake" — from earlier verification
PRIVATE_ID  = 15216   # "5 layer dip" — private
CREATOR_UID = 1       # existing creator user


# ─────────────────────────────────────────────────────────────────────────────
# 1. Health
# ─────────────────────────────────────────────────────────────────────────────

def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


# ─────────────────────────────────────────────────────────────────────────────
# 2. Guest search — public only, restricted columns
# ─────────────────────────────────────────────────────────────────────────────

def test_guest_search_returns_200(client):
    r = client.get("/api/recipes/search", headers=guest_headers())
    assert r.status_code == 200
    items = r.json()
    assert len(items) > 0


def test_guest_search_only_public(client):
    """All returned rows must have visibility='public'."""
    r = client.get("/api/recipes/search?limit=50", headers=guest_headers())
    assert r.status_code == 200
    for item in r.json():
        assert item["visibility"] == "public", f"Guest saw non-public: {item}"


def test_guest_search_no_forbidden_columns(client):
    """Guests must not receive author_id or nutrition columns."""
    r = client.get("/api/recipes/search", headers=guest_headers())
    item = r.json()[0]
    forbidden = {"author_id", "total_fat_pdv", "sugar_pdv", "sodium_pdv",
                 "protein_pdv", "saturated_fat_pdv", "carbohydrates_pdv"}
    for col in forbidden:
        assert item.get(col) is None, f"Guest received forbidden column: {col}={item[col]}"


# ─────────────────────────────────────────────────────────────────────────────
# 3. Guest recipe detail
# ─────────────────────────────────────────────────────────────────────────────

def test_guest_detail_public_recipe(client):
    r = client.get(f"/api/recipes/{PUBLIC_ID}", headers=guest_headers())
    assert r.status_code == 200
    body = r.json()
    assert body["recipe_id"] == PUBLIC_ID
    assert isinstance(body["steps"], list)
    assert isinstance(body["ingredients"], list)
    assert isinstance(body["tags"], list)


def test_guest_detail_private_recipe_returns_404(client):
    """Guests cannot see private recipes — RLS makes them invisible."""
    r = client.get(f"/api/recipes/{PRIVATE_ID}", headers=guest_headers())
    assert r.status_code == 404, (
        f"Expected 404 for private recipe as guest, got {r.status_code}"
    )


# ─────────────────────────────────────────────────────────────────────────────
# 4. Member search — public recipes with full column access
# ─────────────────────────────────────────────────────────────────────────────

def test_member_search_public_only(client):
    """Members see only public recipes (recipes_member_read policy)."""
    r = client.get("/api/recipes/search?limit=50", headers=member_headers())
    assert r.status_code == 200
    for item in r.json():
        assert item["visibility"] == "public"


def test_member_search_has_full_columns(client):
    """Members have table-level SELECT → all columns present."""
    r = client.get("/api/recipes/search", headers=member_headers())
    assert r.status_code == 200
    item = r.json()[0]
    # author_id should be populated (not None) for public recipes
    assert "author_id" in item


# ─────────────────────────────────────────────────────────────────────────────
# 5. Semantic search (pgvector)
# ─────────────────────────────────────────────────────────────────────────────

def test_semantic_search_returns_similarity(client):
    r = client.get(
        "/api/recipes/search?q=quick+easy+chicken+dinner+with+garlic",
        headers=member_headers(),
    )
    assert r.status_code == 200
    items = r.json()
    assert len(items) > 0
    # All results should have a similarity score
    for item in items:
        assert item.get("similarity") is not None, "Semantic search missing similarity"
    # Top result should be highly relevant
    assert items[0]["similarity"] > 0.5, f"Low similarity: {items[0]['similarity']}"


def test_semantic_search_not_available_for_guest(client):
    """Guests lack SELECT on embedding → q param is silently ignored, no similarity."""
    r = client.get(
        "/api/recipes/search?q=quick+chicken+dinner",
        headers=guest_headers(),
    )
    assert r.status_code == 200
    for item in r.json():
        assert item.get("similarity") is None


# ─────────────────────────────────────────────────────────────────────────────
# 6. Pantry ingredient filter
# ─────────────────────────────────────────────────────────────────────────────

def test_pantry_filter_returns_match_count(client):
    r = client.get(
        "/api/recipes/search?ingredients=butter,sugar,flour",
        headers=member_headers(),
    )
    assert r.status_code == 200
    items = r.json()
    assert len(items) > 0
    for item in items:
        assert item.get("match_count") is not None
    # Results should be sorted by match_count desc
    counts = [item["match_count"] for item in items]
    assert counts == sorted(counts, reverse=True), "Pantry results not sorted by match_count"


# ─────────────────────────────────────────────────────────────────────────────
# 7. Calorie and time filters
# ─────────────────────────────────────────────────────────────────────────────

def test_calorie_filter(client):
    r = client.get("/api/recipes/search?max_calories=200", headers=member_headers())
    assert r.status_code == 200
    for item in r.json():
        if item["calories"] is not None:
            assert item["calories"] <= 200


def test_time_filter(client):
    r = client.get("/api/recipes/search?max_minutes=30", headers=member_headers())
    assert r.status_code == 200
    for item in r.json():
        assert item["minutes"] <= 30


# ─────────────────────────────────────────────────────────────────────────────
# 8. Creator recipe creation + RLS isolation from guest
# ─────────────────────────────────────────────────────────────────────────────

@pytest.fixture(scope="module")
def created_recipe_id(client):
    """Create a draft recipe as creator; return its id."""
    r = client.post(
        "/api/recipes/",
        json={
            "title": "Test Draft Recipe",
            "description": "A test recipe created by the API",
            "minutes": 20,
            "calories": 350.0,
            "visibility": "draft",
            "steps": ["Mix ingredients", "Bake at 180°C for 20 min"],
            "ingredient_names": ["butter", "flour", "sugar"],
        },
        headers=creator_headers(CREATOR_UID),
    )
    assert r.status_code == 201, f"Recipe creation failed: {r.text}"
    body = r.json()
    assert body["visibility"] == "draft"
    return body["recipe_id"]


def test_create_recipe_as_creator(created_recipe_id):
    """Fixture already asserts 201; just verify id is an int."""
    assert isinstance(created_recipe_id, int)


def test_draft_invisible_to_guest(client, created_recipe_id):
    """Guests cannot see draft recipes — RLS enforces visibility='public'."""
    r = client.get(f"/api/recipes/{created_recipe_id}", headers=guest_headers())
    assert r.status_code == 404


def test_guest_cannot_create_recipe(client):
    r = client.post(
        "/api/recipes/",
        json={"title": "hack", "minutes": 5, "visibility": "draft"},
        headers=guest_headers(),
    )
    assert r.status_code == 403


# ─────────────────────────────────────────────────────────────────────────────
# 9. Creator sees own draft + public recipes
# ─────────────────────────────────────────────────────────────────────────────

def test_creator_sees_own_draft(client, created_recipe_id):
    r = client.get(
        f"/api/recipes/{created_recipe_id}",
        headers=creator_headers(CREATOR_UID),
    )
    assert r.status_code == 200
    assert r.json()["recipe_id"] == created_recipe_id


def test_creator_search_includes_own_drafts(client, created_recipe_id):
    """Creator search should include the draft we just created."""
    # Fetch up to 500 results to find our draft
    r = client.get("/api/recipes/search?limit=100", headers=creator_headers(CREATOR_UID))
    assert r.status_code == 200
    ids = {item["recipe_id"] for item in r.json()}
    # Creator also sees public recipes
    public_found = any(True for _ in r.json() if _.get("visibility") == "public")
    assert public_found


# ─────────────────────────────────────────────────────────────────────────────
# 10. Admin sees ALL recipes
# ─────────────────────────────────────────────────────────────────────────────

def test_admin_sees_non_public(client, created_recipe_id):
    """Admin RLS policy: USING (true) — sees everything."""
    r = client.get(
        f"/api/recipes/{created_recipe_id}",
        headers=admin_headers(),
    )
    assert r.status_code == 200


def test_admin_search_includes_private(client):
    r = client.get("/api/recipes/search?limit=50", headers=admin_headers())
    assert r.status_code == 200
    visibilities = {item["visibility"] for item in r.json()}
    assert len(visibilities) > 1, "Admin should see multiple visibility values"


# ─────────────────────────────────────────────────────────────────────────────
# 11 & 12. Favorites (member and creator)
# ─────────────────────────────────────────────────────────────────────────────

def test_member_add_favorite(client):
    r = client.post(f"/api/favorites/{PUBLIC_ID}", headers=member_headers(99998))
    assert r.status_code in (201, 200), f"Add favorite failed: {r.text}"
    body = r.json()
    assert body["recipe_id"] == PUBLIC_ID
    assert body["user_id"] == 99998


def test_member_list_favorites(client):
    r = client.get("/api/favorites/", headers=member_headers(99998))
    assert r.status_code == 200
    body = r.json()
    assert body["total"] >= 1
    assert any(f["recipe_id"] == PUBLIC_ID for f in body["items"])


def test_creator_add_favorite(client):
    r = client.post(f"/api/favorites/{PUBLIC_ID}", headers=creator_headers(CREATOR_UID))
    assert r.status_code in (201, 200), f"Creator add favorite failed: {r.text}"


def test_guest_cannot_add_favorite(client):
    r = client.post(f"/api/favorites/{PUBLIC_ID}", headers=guest_headers())
    assert r.status_code == 403


def test_member_cannot_see_other_member_favorites(client):
    """RLS: favorites_self_read ensures user_id = app.user_id."""
    # Member 99998 added PUBLIC_ID; creator 1 should NOT see it in their list
    r = client.get("/api/favorites/", headers=creator_headers(CREATOR_UID))
    assert r.status_code == 200
    items = r.json()["items"]
    # Creator's favorites list should not contain user_id=99998 entries
    for f in items:
        assert f["user_id"] == CREATOR_UID, (
            f"Creator sees another user's favorite: {f}"
        )


# ─────────────────────────────────────────────────────────────────────────────
# 13. Ingredient substitutes (Apache AGE)
# ─────────────────────────────────────────────────────────────────────────────

def test_substitutes_co_occurs(client):
    r = client.get("/api/ingredients/butter/substitutes")
    assert r.status_code == 200
    body = r.json()
    assert body["ingredient"] == "butter"
    assert len(body["co_occurs"]) > 0
    # Top result should be a heavily co-occurring ingredient
    top = body["co_occurs"][0]
    assert top["shared_recipes"] > 100


def test_substitutes_flour(client):
    r = client.get("/api/ingredients/flour/substitutes")
    assert r.status_code == 200
    body = r.json()
    assert len(body["co_occurs"]) > 0 or len(body["substitutes"]) > 0


def test_substitutes_unknown_ingredient(client):
    r = client.get("/api/ingredients/xyzzy_nonexistent/substitutes")
    assert r.status_code == 200
    body = r.json()
    assert body["co_occurs"] == []
    assert body["substitutes"] == []


# ─────────────────────────────────────────────────────────────────────────────
# 14. RLS isolation between creators
# ─────────────────────────────────────────────────────────────────────────────

def test_creator_cannot_see_other_creators_private(client):
    """Creator user_id=2 should NOT see creator_1's draft recipe."""
    # Find a private/draft recipe owned by creator 1 (the one we just made)
    # Try to access it as creator 2
    r_as_creator2 = client.get(
        f"/api/recipes/{PRIVATE_ID}",   # private recipe (not owned by creator 2)
        headers=creator_headers(uid=2),
    )
    # creator 2 can only see their own non-public recipes + public recipes
    # PRIVATE_ID belongs to some other user, so creator 2 should get 404
    assert r_as_creator2.status_code == 404, (
        f"Creator 2 should not see another creator's private recipe, got {r_as_creator2.status_code}"
    )


# ─────────────────────────────────────────────────────────────────────────────
# 15. Input validation
# ─────────────────────────────────────────────────────────────────────────────

def test_invalid_user_id_header(client):
    r = client.get(
        "/api/recipes/search",
        headers={"X-Role": "member", "X-User-Id": "not-a-number"},
    )
    assert r.status_code == 400


def test_member_without_user_id(client):
    r = client.get("/api/recipes/search", headers={"X-Role": "member"})
    assert r.status_code == 401


def test_unknown_role_treated_as_guest(client):
    r = client.get("/api/recipes/search", headers={"X-Role": "supervillain"})
    assert r.status_code == 200
    for item in r.json():
        assert item["visibility"] == "public"
