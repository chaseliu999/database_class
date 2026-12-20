"""
backend/models.py

Pydantic request/response schemas.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, Field


# ── Recipes ───────────────────────────────────────────────────────────────────

class RecipeSummary(BaseModel):
    """Fields visible to culinary_guest (column-level grants)."""
    recipe_id: int
    title: str
    description: str | None = None
    minutes: int
    calories: float | None = None
    created_at: Any = None      # date
    visibility: str
    # non-guest extras (None when role=guest)
    author_id: int | None = None
    total_fat_pdv: float | None = None
    sugar_pdv: float | None = None
    sodium_pdv: float | None = None
    protein_pdv: float | None = None
    saturated_fat_pdv: float | None = None
    carbohydrates_pdv: float | None = None
    # semantic search score (None when no query embedding used)
    similarity: float | None = None
    # pantry match count (None when no ingredient filter)
    match_count: int | None = None


class RecipeDetail(RecipeSummary):
    steps: list[dict[str, Any]] = []        # [{step_number, instruction}]
    ingredients: list[str] = []
    tags: list[str] = []


class RecipeCreate(BaseModel):
    title: str = Field(..., min_length=1)
    description: str | None = None
    minutes: int = Field(..., ge=0)
    calories: float | None = Field(None, ge=0)
    visibility: str = Field("draft", pattern="^(public|private|draft)$")
    steps: list[str] = []
    ingredient_names: list[str] = []


class RecipeCreated(BaseModel):
    recipe_id: int
    visibility: str
    message: str = "Recipe created"


# ── Favorites ─────────────────────────────────────────────────────────────────

class FavoriteItem(BaseModel):
    user_id: int
    recipe_id: int
    saved_at: Any = None


class FavoritesResponse(BaseModel):
    items: list[FavoriteItem]
    total: int


# ── Ingredients / Graph ───────────────────────────────────────────────────────

class CoOccurrence(BaseModel):
    ingredient: str
    shared_recipes: int


class Substitute(BaseModel):
    substitute: str
    similarity: float


class SubstitutesResponse(BaseModel):
    ingredient: str
    co_occurs: list[CoOccurrence] = []
    substitutes: list[Substitute] = []
