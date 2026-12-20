/**
 * RecipeCard.jsx
 *
 * Compact recipe result card.  Adapts displayed information to the current role:
 *   • Guests: no author_id, no nutrition, similarity badge hidden
 *   • Members+: full columns + similarity score when semantic search was used
 *   • Admin: shows visibility badge for private/draft recipes
 */

const VISIBILITY_BADGE = {
  public:  { label: '👁️ Public',  cls: 'bg-green-100 text-green-700' },
  private: { label: '🔒 Private', cls: 'bg-orange-100 text-orange-700' },
  draft:   { label: '✏️ Draft',   cls: 'bg-gray-100 text-gray-600' },
};

function simColor(sim) {
  if (sim >= 0.7) return 'bg-green-100 text-green-700';
  if (sim >= 0.5) return 'bg-yellow-100 text-yellow-700';
  return 'bg-gray-100 text-gray-500';
}

export default function RecipeCard({ recipe, role, onSelect, onFavorite, isFavorited }) {
  const vis = VISIBILITY_BADGE[recipe.visibility] ?? VISIBILITY_BADGE.public;
  const isGuest = role === 'guest';
  const showAllCols = !isGuest;

  return (
    <article className="card flex flex-col gap-3 p-4 animate-fade-in">
      {/* Header row */}
      <div className="flex items-start justify-between gap-2">
        <h3
          className="cursor-pointer text-sm font-semibold leading-snug text-gray-900
                     hover:text-indigo-700 transition-colors line-clamp-2"
          onClick={() => onSelect(recipe.recipe_id)}
        >
          {recipe.title}
        </h3>
        {/* Visibility badge — always shown so demos can spot non-public recipes */}
        {(recipe.visibility !== 'public' || role === 'admin') && (
          <span className={`badge shrink-0 ${vis.cls}`}>{vis.label}</span>
        )}
      </div>

      {/* Meta row */}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-gray-500">
        {recipe.minutes != null && (
          <span>⏱️ {recipe.minutes} min</span>
        )}
        {recipe.calories != null && (
          <span>🔥 {Math.round(recipe.calories)} cal</span>
        )}
        {showAllCols && recipe.author_id != null && (
          <span className="text-gray-400">by #{recipe.author_id}</span>
        )}
      </div>

      {/* Score badges */}
      <div className="flex flex-wrap gap-1.5">
        {recipe.similarity != null && (
          <span className={`badge ${simColor(recipe.similarity)}`}>
            🔍 {(recipe.similarity * 100).toFixed(0)}% match
          </span>
        )}
        {recipe.match_count != null && (
          <span className="badge bg-indigo-100 text-indigo-700">
            🥘 {recipe.match_count} pantry hits
          </span>
        )}
      </div>

      {/* Description snippet */}
      {recipe.description && (
        <p className="text-xs text-gray-500 line-clamp-2 leading-relaxed">
          {recipe.description}
        </p>
      )}

      {/* Actions */}
      <div className="mt-auto flex items-center gap-2 pt-1">
        <button
          className="btn-primary flex-1 justify-center text-xs"
          onClick={() => onSelect(recipe.recipe_id)}
        >
          View Details
        </button>
        {role !== 'guest' && (
          <button
            title={isFavorited ? 'Remove favorite' : 'Add to favorites'}
            onClick={() => onFavorite(recipe.recipe_id)}
            className={`btn text-base ${
              isFavorited
                ? 'text-red-500 bg-red-50 ring-red-200 hover:bg-red-100'
                : 'text-gray-400 bg-gray-50 ring-gray-200 hover:text-red-400 hover:bg-red-50'
            }`}
          >
            {isFavorited ? '❤️' : '🤍'}
          </button>
        )}
      </div>
    </article>
  );
}
