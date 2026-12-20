/**
 * src/api.js
 *
 * Thin wrapper around fetch that injects X-Role / X-User-Id headers on every
 * request so PostgreSQL RLS policies fire correctly on the backend.
 */

export function buildHeaders(role, userId) {
  const h = { 'Content-Type': 'application/json', 'X-Role': role };
  if (userId) h['X-User-Id'] = String(userId);
  return h;
}

async function request(method, path, { role, userId, body, params } = {}) {
  let url = path;
  if (params) {
    const q = new URLSearchParams(
      Object.entries(params).filter(([, v]) => v !== undefined && v !== '' && v !== null),
    );
    if ([...q].length) url += '?' + q.toString();
  }
  const res = await fetch(url, {
    method,
    headers: buildHeaders(role, userId),
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  const json = await res.json().catch(() => null);
  if (!res.ok) throw { status: res.status, detail: json?.detail ?? res.statusText };
  return json;
}

// ── Recipes ───────────────────────────────────────────────────────────────────

export const searchRecipes = (role, userId, params) =>
  request('GET', '/api/recipes/search', { role, userId, params });

export const getRecipe = (role, userId, id) =>
  request('GET', `/api/recipes/${id}`, { role, userId });

export const createRecipe = (role, userId, data) =>
  request('POST', '/api/recipes/', { role, userId, body: data });

// ── Favorites ─────────────────────────────────────────────────────────────────

export const addFavorite = (role, userId, recipeId) =>
  request('POST', `/api/favorites/${recipeId}`, { role, userId });

export const listFavorites = (role, userId) =>
  request('GET', '/api/favorites/', { role, userId });

// ── Ingredients / AGE ─────────────────────────────────────────────────────────

export const getSubstitutes = (name) =>
  request('GET', `/api/ingredients/${encodeURIComponent(name)}/substitutes`);
