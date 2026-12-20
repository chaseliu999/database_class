/**
 * RecipeModal.jsx
 *
 * Full-screen-height right-side drawer showing recipe detail.
 *
 * Role-aware content:
 *   • Guests: steps + ingredients visible, nutrition panel locked
 *   • Members+: full nutrition table
 *   • Creator/Admin: visibility badge + author info
 *
 * Each ingredient is clickable → fires onIngredientClick → opens AGE explorer.
 */

import { useEffect, useState } from 'react';
import { getRecipe, addFavorite } from '../api.js';

const NUTRITION_FIELDS = [
  { key: 'total_fat_pdv',      label: 'Total Fat'       },
  { key: 'saturated_fat_pdv', label: 'Saturated Fat'   },
  { key: 'sodium_pdv',         label: 'Sodium'          },
  { key: 'sugar_pdv',          label: 'Sugar'           },
  { key: 'carbohydrates_pdv', label: 'Carbohydrates'   },
  { key: 'protein_pdv',        label: 'Protein'         },
];

function NutritionBar({ value }) {
  if (value == null) return <span className="text-gray-400">—</span>;
  const pct = Math.min(100, Math.round(value));
  return (
    <div className="flex items-center gap-2">
      <div className="h-1.5 w-24 rounded-full bg-gray-100 overflow-hidden">
        <div
          className={`h-full rounded-full ${pct > 80 ? 'bg-red-400' : pct > 40 ? 'bg-yellow-400' : 'bg-green-400'}`}
          style={{ width: `${pct}%` }}
        />
      </div>
      <span className="text-xs text-gray-600">{pct}% DV</span>
    </div>
  );
}

export default function RecipeModal({ recipeId, role, userId, onClose, onIngredientClick }) {
  const [recipe, setRecipe] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [favorited, setFavorited] = useState(false);
  const [favMsg, setFavMsg] = useState('');

  const isGuest = role === 'guest';
  const canFav  = !isGuest;

  useEffect(() => {
    if (!recipeId) return;
    setLoading(true);
    setError(null);
    setRecipe(null);
    getRecipe(role, userId, recipeId)
      .then(setRecipe)
      .catch((e) => setError(e.detail ?? 'Failed to load recipe'))
      .finally(() => setLoading(false));
  }, [recipeId, role, userId]);

  async function handleFavorite() {
    try {
      await addFavorite(role, userId, recipeId);
      setFavorited(true);
      setFavMsg('Added to favorites!');
      setTimeout(() => setFavMsg(''), 2000);
    } catch (e) {
      setFavMsg(e.detail ?? 'Could not add favorite');
      setTimeout(() => setFavMsg(''), 3000);
    }
  }

  // Close on backdrop click or Escape
  useEffect(() => {
    const handler = (e) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, [onClose]);

  return (
    /* Backdrop */
    <div
      className="fixed inset-0 z-50 flex justify-end bg-black/40 backdrop-blur-sm"
      onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}
    >
      {/* Drawer */}
      <div className="relative flex h-full w-full max-w-xl flex-col bg-white shadow-2xl animate-slide-in overflow-hidden">
        {/* Close */}
        <button
          onClick={onClose}
          className="absolute right-4 top-4 z-10 rounded-full p-1.5 text-gray-400 hover:bg-gray-100 hover:text-gray-700"
        >
          ✕
        </button>

        {loading && (
          <div className="flex flex-1 items-center justify-center text-gray-400">
            <div className="animate-spin text-3xl">⏳</div>
          </div>
        )}

        {error && (
          <div className="m-6 rounded-lg bg-red-50 p-4 text-sm text-red-600">
            {error}
          </div>
        )}

        {recipe && (
          <div className="flex flex-col h-full overflow-y-auto">
            {/* Hero header */}
            <div className="bg-gradient-to-br from-indigo-50 to-purple-50 p-6 pb-5">
              <div className="flex items-start gap-2 mb-3">
                {recipe.visibility !== 'public' && (
                  <span className={`badge text-xs ${
                    recipe.visibility === 'private' ? 'bg-orange-100 text-orange-700' : 'bg-gray-100 text-gray-600'
                  }`}>
                    {recipe.visibility === 'private' ? '🔒 Private' : '✏️ Draft'}
                  </span>
                )}
              </div>
              <h2 className="text-xl font-bold text-gray-900 leading-snug mb-3">
                {recipe.title}
              </h2>
              <div className="flex flex-wrap gap-4 text-sm text-gray-600">
                {recipe.minutes != null && <span>⏱️ <strong>{recipe.minutes}</strong> min</span>}
                {recipe.calories != null && <span>🔥 <strong>{Math.round(recipe.calories)}</strong> cal</span>}
                {!isGuest && recipe.author_id && <span>👤 Author #{recipe.author_id}</span>}
              </div>
              {recipe.description && (
                <p className="mt-3 text-sm text-gray-600 leading-relaxed">{recipe.description}</p>
              )}

              {/* Favorite */}
              {canFav && (
                <div className="mt-4 flex items-center gap-3">
                  <button
                    onClick={handleFavorite}
                    className={`btn text-sm ${
                      favorited
                        ? 'bg-red-500 text-white hover:bg-red-600 ring-red-400'
                        : 'bg-white text-gray-700 ring-gray-200 hover:bg-red-50 hover:text-red-500'
                    }`}
                  >
                    {favorited ? '❤️ Favorited' : '🤍 Add to Favorites'}
                  </button>
                  {favMsg && <span className="text-xs text-gray-500">{favMsg}</span>}
                </div>
              )}
            </div>

            <div className="flex flex-col gap-6 p-6">
              {/* Ingredients */}
              {recipe.ingredients?.length > 0 && (
                <section>
                  <h3 className="mb-3 text-sm font-semibold uppercase tracking-wider text-gray-500">
                    Ingredients
                    <span className="ml-2 text-xs font-normal normal-case text-indigo-500">
                      (click to explore substitutes)
                    </span>
                  </h3>
                  <div className="flex flex-wrap gap-2">
                    {recipe.ingredients.map((ing) => (
                      <button
                        key={ing}
                        onClick={() => onIngredientClick(ing)}
                        className="rounded-full border border-gray-200 bg-gray-50 px-3 py-1 text-xs
                                   text-gray-700 hover:border-indigo-300 hover:bg-indigo-50
                                   hover:text-indigo-700 transition-colors"
                      >
                        🥕 {ing}
                      </button>
                    ))}
                  </div>
                </section>
              )}

              {/* Steps */}
              {recipe.steps?.length > 0 && (
                <section>
                  <h3 className="mb-3 text-sm font-semibold uppercase tracking-wider text-gray-500">
                    Instructions
                  </h3>
                  <ol className="space-y-3">
                    {recipe.steps.map((step, idx) => (
                      <li key={step.step_number ?? idx} className="flex gap-3 text-sm">
                        <span className="flex h-6 w-6 shrink-0 items-center justify-center rounded-full
                                         bg-indigo-100 text-xs font-bold text-indigo-700">
                          {step.step_number ?? idx + 1}
                        </span>
                        <span className="text-gray-700 leading-relaxed">{step.instruction}</span>
                      </li>
                    ))}
                  </ol>
                </section>
              )}

              {/* Tags */}
              {recipe.tags?.length > 0 && (
                <section>
                  <h3 className="mb-2 text-sm font-semibold uppercase tracking-wider text-gray-500">Tags</h3>
                  <div className="flex flex-wrap gap-1.5">
                    {recipe.tags.map((t) => (
                      <span key={t} className="badge bg-gray-100 text-gray-600">{t}</span>
                    ))}
                  </div>
                </section>
              )}

              {/* Nutrition */}
              <section>
                <h3 className="mb-3 text-sm font-semibold uppercase tracking-wider text-gray-500">
                  Nutrition Facts
                </h3>
                {isGuest ? (
                  <div className="rounded-lg border border-dashed border-gray-200 bg-gray-50 p-4 text-center">
                    <p className="text-sm text-gray-500">
                      🔒 <strong>Nutrition data</strong> is available to registered members.
                    </p>
                    <p className="mt-1 text-xs text-gray-400">
                      Switch to <strong>Member</strong> role to see % Daily Values.
                    </p>
                    <p className="mt-2 text-xs text-indigo-500 font-mono">
                      PostgreSQL column-level privilege: culinary_guest has no SELECT on nutrition columns
                    </p>
                  </div>
                ) : (
                  <div className="rounded-lg border border-gray-100 divide-y divide-gray-50">
                    {NUTRITION_FIELDS.map(({ key, label }) => (
                      <div key={key} className="flex items-center justify-between px-3 py-2.5">
                        <span className="text-xs text-gray-600">{label}</span>
                        <NutritionBar value={recipe[key]} />
                      </div>
                    ))}
                  </div>
                )}
              </section>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
