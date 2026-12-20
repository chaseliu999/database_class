/**
 * IngredientExplorer.jsx
 *
 * Slide-in left panel showing Apache AGE graph results for a chosen ingredient:
 *   • CO_OCCURS  — most frequently paired ingredients (by shared recipe count)
 *   • SUBSTITUTES_FOR — name-based substitutes (Jaccard similarity score)
 *
 * Each co-occurring ingredient is itself clickable to pivot the exploration.
 */

import { useEffect, useState } from 'react';
import { getSubstitutes } from '../api.js';

function CoRow({ item, onClick }) {
  const max = 6000;
  const pct = Math.min(100, Math.round((item.shared_recipes / max) * 100));
  return (
    <button
      onClick={() => onClick(item.ingredient)}
      className="group flex w-full items-center gap-3 rounded-lg px-3 py-2.5 text-left
                 hover:bg-indigo-50 transition-colors"
    >
      <span className="text-base">🥘</span>
      <div className="flex-1 min-w-0">
        <div className="text-sm font-medium text-gray-800 group-hover:text-indigo-700 truncate">
          {item.ingredient}
        </div>
        <div className="mt-1 flex items-center gap-2">
          <div className="h-1 flex-1 rounded-full bg-gray-100 overflow-hidden">
            <div
              className="h-full rounded-full bg-indigo-400 group-hover:bg-indigo-500 transition-all"
              style={{ width: `${pct}%` }}
            />
          </div>
          <span className="text-xs text-gray-400 shrink-0">
            {item.shared_recipes.toLocaleString()} recipes
          </span>
        </div>
      </div>
    </button>
  );
}

function SubRow({ item }) {
  const pct = Math.round(item.similarity * 100);
  return (
    <div className="flex items-center gap-3 rounded-lg px-3 py-2.5">
      <span className="text-base">🔄</span>
      <div className="flex-1 min-w-0">
        <div className="text-sm font-medium text-gray-800 truncate">{item.substitute}</div>
        <div className="text-xs text-gray-400">Jaccard similarity: {item.similarity.toFixed(4)}</div>
      </div>
      <span className="badge bg-purple-100 text-purple-700">{pct}%</span>
    </div>
  );
}

export default function IngredientExplorer({ ingredient, onClose }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [history, setHistory] = useState([]);

  function load(name) {
    setLoading(true);
    setData(null);
    getSubstitutes(name)
      .then(setData)
      .catch(() => setData({ co_occurs: [], substitutes: [] }))
      .finally(() => setLoading(false));
  }

  useEffect(() => {
    if (!ingredient) return;
    setHistory([ingredient]);
    load(ingredient);
  }, [ingredient]);

  function pivot(name) {
    setHistory((h) => [...h, name]);
    load(name);
  }

  function goBack() {
    if (history.length <= 1) return;
    const prev = history[history.length - 2];
    setHistory((h) => h.slice(0, -1));
    load(prev);
  }

  const current = history[history.length - 1] ?? ingredient;

  useEffect(() => {
    const handler = (e) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', handler);
    return () => window.removeEventListener('keydown', handler);
  }, [onClose]);

  return (
    <div
      className="fixed inset-0 z-50 flex bg-black/30 backdrop-blur-sm"
      onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}
    >
      {/* Panel slides in from left */}
      <div className="relative flex h-full w-full max-w-sm flex-col bg-white shadow-2xl overflow-hidden"
           style={{ animation: 'slideInLeft 0.25s ease-out' }}>
        {/* Header */}
        <div className="border-b border-gray-100 bg-gradient-to-r from-indigo-50 to-purple-50 p-4">
          <div className="flex items-center justify-between mb-2">
            <div className="flex items-center gap-2">
              {history.length > 1 && (
                <button
                  onClick={goBack}
                  className="rounded-lg p-1 text-gray-400 hover:bg-white hover:text-gray-700"
                >
                  ←
                </button>
              )}
              <div>
                <p className="text-xs text-indigo-500 font-medium uppercase tracking-wider">
                  Apache AGE Graph
                </p>
                <h2 className="text-lg font-bold text-gray-900 capitalize">{current}</h2>
              </div>
            </div>
            <button
              onClick={onClose}
              className="rounded-full p-1.5 text-gray-400 hover:bg-white hover:text-gray-700"
            >
              ✕
            </button>
          </div>

          {/* Breadcrumb */}
          {history.length > 1 && (
            <div className="flex flex-wrap gap-1 mt-1">
              {history.map((h, i) => (
                <span key={i} className="text-xs text-gray-400">
                  {i > 0 && '→ '}
                  <span className={i === history.length - 1 ? 'text-indigo-600 font-medium' : ''}>
                    {h}
                  </span>
                </span>
              ))}
            </div>
          )}
        </div>

        {loading && (
          <div className="flex flex-1 items-center justify-center text-gray-400">
            <div className="text-center">
              <div className="animate-spin text-3xl mb-2">🔍</div>
              <p className="text-sm">Querying graph…</p>
              <p className="text-xs text-gray-300 mt-1">Cypher via Apache AGE</p>
            </div>
          </div>
        )}

        {data && !loading && (
          <div className="flex-1 overflow-y-auto">
            {/* CO_OCCURS */}
            <section className="p-4">
              <h3 className="mb-1 text-xs font-semibold uppercase tracking-wider text-gray-400">
                Most Co-occurring Ingredients
              </h3>
              <p className="mb-3 text-xs text-gray-400">
                Pairs sharing the most public recipes · click to explore
              </p>
              {data.co_occurs.length === 0 ? (
                <p className="text-sm text-gray-400 py-4 text-center">No co-occurrence data</p>
              ) : (
                <div className="space-y-0.5">
                  {data.co_occurs.map((item) => (
                    <CoRow key={item.ingredient} item={item} onClick={pivot} />
                  ))}
                </div>
              )}
            </section>

            {/* SUBSTITUTES_FOR */}
            {data.substitutes.length > 0 && (
              <section className="border-t border-gray-100 p-4">
                <h3 className="mb-1 text-xs font-semibold uppercase tracking-wider text-gray-400">
                  Name-based Substitutes
                </h3>
                <p className="mb-3 text-xs text-gray-400">
                  Shares first word · SUBSTITUTES_FOR edges · Jaccard similarity
                </p>
                <div className="space-y-0.5">
                  {data.substitutes.map((item) => (
                    <SubRow key={item.substitute} item={item} />
                  ))}
                </div>
              </section>
            )}

            {data.co_occurs.length === 0 && data.substitutes.length === 0 && (
              <div className="p-8 text-center text-sm text-gray-400">
                <p className="text-3xl mb-2">🌐</p>
                <p>No graph data for <strong>"{current}"</strong></p>
                <p className="text-xs mt-1 text-gray-300">
                  Ingredient may not appear in public recipes
                </p>
              </div>
            )}
          </div>
        )}

        {/* Footer note */}
        <div className="border-t border-gray-100 bg-gray-50 px-4 py-2 text-xs text-gray-400">
          🗃️ Apache AGE 1.8.0 · culinary_graph ·{' '}
          {data ? `${data.co_occurs.length} pairs` : '—'}
        </div>
      </div>
    </div>
  );
}
