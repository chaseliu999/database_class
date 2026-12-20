/**
 * src/App.jsx
 *
 * Root component.  Owns global state:
 *   role / userId      — forwarded as X-Role / X-User-Id headers on every request
 *   selectedRecipeId   — open RecipeModal when set
 *   selectedIngredient — open IngredientExplorer when set
 *   favoriteIds        — optimistically tracked Set<number>
 *
 * Layout:
 *   [RoleSwitcher] fixed top bar
 *   [SearchPanel]  left/main column  |  [CreatorStudio] right sidebar
 *   [RecipeModal]  overlay drawer (right)
 *   [IngredientExplorer] overlay drawer (left)
 */

import { useCallback, useState } from 'react';
import RoleSwitcher        from './components/RoleSwitcher.jsx';
import SearchPanel         from './components/SearchPanel.jsx';
import RecipeModal         from './components/RecipeModal.jsx';
import IngredientExplorer  from './components/IngredientExplorer.jsx';
import CreatorStudio       from './components/CreatorStudio.jsx';
import { addFavorite }     from './api.js';

export default function App() {
  const [role,               setRole]               = useState('guest');
  const [userId,             setUserId]             = useState('');
  const [selectedRecipeId,   setSelectedRecipeId]   = useState(null);
  const [selectedIngredient, setSelectedIngredient] = useState(null);
  const [favoriteIds,        setFavoriteIds]        = useState(new Set());
  const [searchKey,          setSearchKey]          = useState(0); // bump to re-fetch

  // Switch role → clear per-role state
  function handleRoleChange(newRole) {
    setRole(newRole);
    setFavoriteIds(new Set());
    setSelectedRecipeId(null);
  }

  // Favorite toggle (optimistic)
  const handleToggleFavorite = useCallback(
    async (recipeId) => {
      if (role === 'guest') return;
      setFavoriteIds((prev) => {
        const next = new Set(prev);
        next.has(recipeId) ? next.delete(recipeId) : next.add(recipeId);
        return next;
      });
      try {
        await addFavorite(role, userId, recipeId);
      } catch {
        // revert on failure
        setFavoriteIds((prev) => {
          const next = new Set(prev);
          next.has(recipeId) ? next.delete(recipeId) : next.add(recipeId);
          return next;
        });
      }
    },
    [role, userId],
  );

  return (
    <div className="min-h-screen bg-gray-50">
      <RoleSwitcher
        role={role}
        userId={userId}
        onRoleChange={handleRoleChange}
        onUserIdChange={setUserId}
      />

      <main className="mx-auto max-w-7xl px-4 py-6">
        {/* Page grid: search (wider) | creator sidebar */}
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-[1fr_340px]">
          {/* Search + results */}
          <SearchPanel
            key={`${role}-${userId}-${searchKey}`}  /* re-mount on role change */
            role={role}
            userId={userId}
            onSelectRecipe={setSelectedRecipeId}
            onSelectIngredient={setSelectedIngredient}
            favoriteIds={favoriteIds}
            onToggleFavorite={handleToggleFavorite}
          />

          {/* Right sidebar */}
          <aside className="space-y-4">
            {/* RLS legend */}
            <div className="card p-4">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-gray-400 mb-3">
                PostgreSQL RLS Legend
              </h3>
              <div className="space-y-2 text-xs">
                {[
                  { icon: '👤', name: 'Guest',   color: 'bg-gray-100 text-gray-600',    desc: 'Public recipes · 7 columns only' },
                  { icon: '🙋', name: 'Member',  color: 'bg-blue-50 text-blue-700',     desc: 'Public recipes · all columns + favorites' },
                  { icon: '✍️', name: 'Creator', color: 'bg-purple-50 text-purple-700', desc: 'Public + own private/draft · can create' },
                  { icon: '🛡️', name: 'Admin',   color: 'bg-red-50 text-red-700',       desc: 'ALL recipes · USING (true)' },
                ].map((r) => (
                  <div key={r.name} className={`rounded-lg px-2.5 py-2 ${r.color}`}>
                    <div className="font-semibold">{r.icon} {r.name}</div>
                    <div className="opacity-75 mt-0.5">{r.desc}</div>
                  </div>
                ))}
              </div>
            </div>

            {/* Tech stack card */}
            <div className="card p-4">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-gray-400 mb-3">
                Stack
              </h3>
              <ul className="space-y-1.5 text-xs text-gray-600">
                <li>🐘 PostgreSQL 18 · RLS · 130k recipes</li>
                <li>🔢 pgvector 0.8.7 · HNSW cosine ANN</li>
                <li>🕸️ Apache AGE 1.8.0 · culinary_graph</li>
                <li>⚡ FastAPI · psycopg3 · per-txn SET LOCAL</li>
                <li>⚛️ React 18 · Vite · Tailwind CSS</li>
              </ul>
            </div>

            {/* Creator Studio */}
            <CreatorStudio
              role={role}
              userId={userId}
              onCreated={() => setSearchKey((k) => k + 1)}
            />
          </aside>
        </div>
      </main>

      {/* Recipe detail drawer */}
      {selectedRecipeId != null && (
        <RecipeModal
          recipeId={selectedRecipeId}
          role={role}
          userId={userId}
          onClose={() => setSelectedRecipeId(null)}
          onIngredientClick={(ing) => {
            setSelectedRecipeId(null);       // close recipe modal first
            setTimeout(() => setSelectedIngredient(ing), 50);
          }}
        />
      )}

      {/* Ingredient / AGE explorer */}
      {selectedIngredient != null && (
        <IngredientExplorer
          ingredient={selectedIngredient}
          onClose={() => setSelectedIngredient(null)}
        />
      )}
    </div>
  );
}
