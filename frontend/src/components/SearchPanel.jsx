/**
 * SearchPanel.jsx
 *
 * Hybrid search combining:
 *   1. Semantic query (pgvector ANN via all-MiniLM-L6-v2)
 *   2. Pantry ingredient tags
 *   3. Max-calorie + max-minutes sliders
 *
 * Re-fetches whenever role, userId, or any filter changes.
 * Displays role-appropriate columns: guests see restricted set.
 */

import { useCallback, useEffect, useRef, useState } from 'react';
import { searchRecipes } from '../api.js';
import RecipeCard from './RecipeCard.jsx';

const LIMIT = 24;

function TagInput({ tags, onChange }) {
  const [input, setInput] = useState('');

  function add() {
    const v = input.trim().toLowerCase();
    if (v && !tags.includes(v)) onChange([...tags, v]);
    setInput('');
  }

  function remove(t) {
    onChange(tags.filter((x) => x !== t));
  }

  return (
    <div className="rounded-lg border border-gray-200 bg-white px-2.5 py-1.5 flex flex-wrap gap-1.5 min-h-[42px]">
      {tags.map((t) => (
        <span
          key={t}
          className="inline-flex items-center gap-1 rounded-full bg-indigo-100 px-2.5 py-0.5 text-xs font-medium text-indigo-700"
        >
          {t}
          <button
            onClick={() => remove(t)}
            className="text-indigo-400 hover:text-indigo-700 leading-none"
          >
            ×
          </button>
        </span>
      ))}
      <input
        value={input}
        onChange={(e) => setInput(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ',') { e.preventDefault(); add(); }
          if (e.key === 'Backspace' && !input && tags.length) remove(tags[tags.length - 1]);
        }}
        onBlur={add}
        className="min-w-[100px] flex-1 bg-transparent text-sm outline-none placeholder:text-gray-400"
        placeholder={tags.length ? 'add ingredient…' : 'chicken, garlic, olive oil…'}
      />
    </div>
  );
}

function Skeleton() {
  return (
    <div className="card p-4 space-y-3 animate-pulse">
      <div className="h-4 w-3/4 rounded bg-gray-100" />
      <div className="h-3 w-1/2 rounded bg-gray-100" />
      <div className="h-3 w-full rounded bg-gray-100" />
      <div className="h-7 rounded bg-gray-100" />
    </div>
  );
}

export default function SearchPanel({
  role,
  userId,
  onSelectRecipe,
  onSelectIngredient,
  favoriteIds,
  onToggleFavorite,
}) {
  const [query, setQuery]           = useState('');
  const [pantry, setPantry]         = useState([]);
  const [maxCal, setMaxCal]         = useState('');
  const [maxMin, setMaxMin]         = useState('');
  const [recipes, setRecipes]       = useState([]);
  const [loading, setLoading]       = useState(false);
  const [error, setError]           = useState(null);
  const [total, setTotal]           = useState(null);
  const [page, setPage]             = useState(0);

  const isGuest = role === 'guest';
  const debounceRef = useRef(null);

  const fetchRecipes = useCallback(
    async (pg = 0) => {
      setLoading(true);
      setError(null);
      try {
        const params = {
          limit: LIMIT,
          offset: pg * LIMIT,
          ...(query && !isGuest && { q: query }),
          ...(pantry.length && { ingredients: pantry.join(',') }),
          ...(maxCal && { max_calories: maxCal }),
          ...(maxMin && { max_minutes: maxMin }),
        };
        const rows = await searchRecipes(role, userId, params);
        setRecipes(rows);
        setTotal(rows.length < LIMIT && pg === 0 ? rows.length : null);
        setPage(pg);
      } catch (e) {
        setError(e.detail ?? 'Search failed');
      } finally {
        setLoading(false);
      }
    },
    [role, userId, query, pantry, maxCal, maxMin, isGuest],
  );

  // Auto-search with debounce when inputs change
  useEffect(() => {
    clearTimeout(debounceRef.current);
    debounceRef.current = setTimeout(() => fetchRecipes(0), 350);
    return () => clearTimeout(debounceRef.current);
  }, [fetchRecipes]);

  const semanticActive = !isGuest && query.length > 0;

  return (
    <div className="flex flex-col gap-4">
      {/* ── Search controls ──────────────────────────────────────────── */}
      <div className="card p-4 space-y-3">
        {/* Semantic query */}
        <div>
          <label className="mb-1 flex items-center gap-2 text-xs font-medium text-gray-500">
            <span>🔍 Semantic Search</span>
            {isGuest && (
              <span className="badge bg-gray-100 text-gray-400">
                🔒 Login for semantic search
              </span>
            )}
            {semanticActive && (
              <span className="badge bg-green-100 text-green-700">
                pgvector · HNSW cosine ANN
              </span>
            )}
          </label>
          <input
            className={`input ${isGuest ? 'bg-gray-50 cursor-not-allowed' : ''}`}
            placeholder={
              isGuest
                ? 'Semantic search requires a Member/Creator/Admin role'
                : 'quick easy chicken dinner with garlic…'
            }
            value={query}
            disabled={isGuest}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>

        {/* Pantry ingredients */}
        <div>
          <label className="mb-1 block text-xs font-medium text-gray-500">
            🥘 Pantry Ingredients <span className="font-normal text-gray-400">(sorted by match count)</span>
          </label>
          <TagInput tags={pantry} onChange={setPantry} />
        </div>

        {/* Filters row */}
        <div className="grid grid-cols-2 gap-3">
          <div>
            <label className="mb-1 block text-xs font-medium text-gray-500">
              ⏱️ Max Minutes
            </label>
            <input
              type="number" min="0"
              className="input"
              placeholder="e.g. 30"
              value={maxMin}
              onChange={(e) => setMaxMin(e.target.value)}
            />
          </div>
          <div>
            <label className="mb-1 block text-xs font-medium text-gray-500">
              🔥 Max Calories
            </label>
            <input
              type="number" min="0"
              className="input"
              placeholder="e.g. 500"
              value={maxCal}
              onChange={(e) => setMaxCal(e.target.value)}
            />
          </div>
        </div>

        {/* Active filter chips */}
        {(query || pantry.length > 0 || maxCal || maxMin) && (
          <button
            className="text-xs text-gray-400 hover:text-red-500 transition-colors"
            onClick={() => { setQuery(''); setPantry([]); setMaxCal(''); setMaxMin(''); }}
          >
            ✕ Clear all filters
          </button>
        )}
      </div>

      {/* ── Results header ────────────────────────────────────────────── */}
      <div className="flex items-center justify-between px-1">
        <p className="text-sm text-gray-500">
          {loading ? (
            <span className="animate-pulse">Searching…</span>
          ) : error ? (
            <span className="text-red-500">⚠ {error}</span>
          ) : (
            <>
              <strong className="text-gray-800">{recipes.length}</strong> recipes
              {semanticActive && ' · sorted by cosine similarity'}
              {pantry.length > 0 && !semanticActive && ' · sorted by pantry match'}
              {!semanticActive && !pantry.length && ' · sorted by ID'}
              {' — '}
              <span className="text-xs capitalize">
                {role === 'guest' ? '🔒 public only' :
                 role === 'member' ? '🙋 public only' :
                 role === 'creator' ? '✍️ public + own recipes' :
                 '🛡️ all recipes'}
              </span>
            </>
          )}
        </p>

        {/* Pagination */}
        <div className="flex items-center gap-2">
          <button
            className="btn-ghost text-xs py-1 px-2"
            disabled={page === 0 || loading}
            onClick={() => fetchRecipes(page - 1)}
          >
            ← Prev
          </button>
          <span className="text-xs text-gray-400">Page {page + 1}</span>
          <button
            className="btn-ghost text-xs py-1 px-2"
            disabled={recipes.length < LIMIT || loading}
            onClick={() => fetchRecipes(page + 1)}
          >
            Next →
          </button>
        </div>
      </div>

      {/* ── Recipe grid ───────────────────────────────────────────────── */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {loading
          ? Array.from({ length: 6 }).map((_, i) => <Skeleton key={i} />)
          : recipes.map((r) => (
              <RecipeCard
                key={r.recipe_id}
                recipe={r}
                role={role}
                onSelect={onSelectRecipe}
                onFavorite={onToggleFavorite}
                isFavorited={favoriteIds.has(r.recipe_id)}
              />
            ))}
      </div>

      {!loading && recipes.length === 0 && !error && (
        <div className="col-span-3 py-16 text-center text-gray-400">
          <p className="text-4xl mb-3">🍽️</p>
          <p className="text-lg font-medium">No recipes found</p>
          <p className="text-sm mt-1">Try different filters or switch to a broader role</p>
        </div>
      )}
    </div>
  );
}
