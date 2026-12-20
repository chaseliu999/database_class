/**
 * CreatorStudio.jsx
 *
 * Panel visible only to creator / admin roles.
 * Submits POST /api/recipes and immediately shows how visibility affects what
 * each role sees — a live RLS proof during the demo.
 */

import { useState } from 'react';
import { createRecipe } from '../api.js';

const DEFAULT_FORM = {
  title: '',
  description: '',
  minutes: 30,
  calories: '',
  visibility: 'draft',
  stepsRaw: '',
  ingredientNamesRaw: '',
};

export default function CreatorStudio({ role, userId, onCreated }) {
  const [form, setForm]       = useState(DEFAULT_FORM);
  const [status, setStatus]   = useState(null); // null | 'loading' | {ok, msg}
  const [expanded, setExpanded] = useState(false);

  if (role !== 'creator' && role !== 'admin') return null;

  function set(key, val) {
    setForm((f) => ({ ...f, [key]: val }));
  }

  async function handleSubmit(e) {
    e.preventDefault();
    setStatus('loading');
    try {
      const steps = form.stepsRaw
        .split('\n')
        .map((s) => s.trim())
        .filter(Boolean);
      const ingredient_names = form.ingredientNamesRaw
        .split(',')
        .map((s) => s.trim().toLowerCase())
        .filter(Boolean);

      const result = await createRecipe(role, userId, {
        title: form.title,
        description: form.description || undefined,
        minutes: Number(form.minutes),
        calories: form.calories ? Number(form.calories) : undefined,
        visibility: form.visibility,
        steps,
        ingredient_names,
      });

      setStatus({
        ok: true,
        msg: `Recipe #${result.recipe_id} created as "${result.visibility}". ` +
             (result.visibility !== 'public'
               ? 'Guests and members CANNOT see it — switch roles to verify.'
               : 'Now visible to everyone.'),
      });
      setForm(DEFAULT_FORM);
      onCreated?.();
    } catch (err) {
      setStatus({ ok: false, msg: err.detail ?? 'Creation failed' });
    }
  }

  return (
    <section className="rounded-xl border border-purple-200 bg-purple-50 overflow-hidden">
      {/* Toggle header */}
      <button
        className="flex w-full items-center justify-between px-4 py-3 text-left"
        onClick={() => setExpanded((x) => !x)}
      >
        <div className="flex items-center gap-2">
          <span className="text-purple-600">✍️</span>
          <span className="font-semibold text-purple-800">Creator Studio</span>
          <span className="badge bg-purple-100 text-purple-600">
            {role === 'admin' ? 'Admin' : 'Creator'}
          </span>
        </div>
        <span className="text-purple-400 text-sm">{expanded ? '▲ collapse' : '▼ expand'}</span>
      </button>

      {expanded && (
        <form onSubmit={handleSubmit} className="border-t border-purple-100 p-4 space-y-4 bg-white">
          <p className="text-xs text-gray-500">
            POST /api/recipes — RLS enforces author_id = your user_id.
            After creating, switch roles to verify visibility isolation.
          </p>

          {/* Title + visibility */}
          <div className="grid grid-cols-3 gap-3">
            <div className="col-span-2">
              <label className="mb-1 block text-xs font-medium text-gray-600">Title *</label>
              <input
                required
                className="input"
                placeholder="My amazing recipe"
                value={form.title}
                onChange={(e) => set('title', e.target.value)}
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-gray-600">Visibility *</label>
              <select
                className="input"
                value={form.visibility}
                onChange={(e) => set('visibility', e.target.value)}
              >
                <option value="draft">✏️ Draft</option>
                <option value="private">🔒 Private</option>
                <option value="public">👁️ Public</option>
              </select>
            </div>
          </div>

          {/* Description */}
          <div>
            <label className="mb-1 block text-xs font-medium text-gray-600">Description</label>
            <input
              className="input"
              placeholder="A short description…"
              value={form.description}
              onChange={(e) => set('description', e.target.value)}
            />
          </div>

          {/* Minutes + calories */}
          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1 block text-xs font-medium text-gray-600">Minutes *</label>
              <input
                type="number" min="0" required className="input"
                value={form.minutes}
                onChange={(e) => set('minutes', e.target.value)}
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-gray-600">Calories</label>
              <input
                type="number" min="0" className="input"
                placeholder="optional"
                value={form.calories}
                onChange={(e) => set('calories', e.target.value)}
              />
            </div>
          </div>

          {/* Steps */}
          <div>
            <label className="mb-1 block text-xs font-medium text-gray-600">
              Steps (one per line)
            </label>
            <textarea
              rows={3}
              className="input resize-none"
              placeholder={"Mix flour and butter\nAdd eggs and milk\nBake at 180°C for 25 min"}
              value={form.stepsRaw}
              onChange={(e) => set('stepsRaw', e.target.value)}
            />
          </div>

          {/* Ingredients */}
          <div>
            <label className="mb-1 block text-xs font-medium text-gray-600">
              Ingredients (comma-separated, must exist in DB)
            </label>
            <input
              className="input"
              placeholder="butter, flour, sugar, eggs"
              value={form.ingredientNamesRaw}
              onChange={(e) => set('ingredientNamesRaw', e.target.value)}
            />
          </div>

          {/* Submit */}
          <div className="flex items-center gap-3">
            <button
              type="submit"
              disabled={status === 'loading'}
              className="btn-primary"
            >
              {status === 'loading' ? '⏳ Creating…' : '🚀 Create Recipe'}
            </button>
            {status && status !== 'loading' && (
              <p className={`text-xs ${status.ok ? 'text-green-600' : 'text-red-600'}`}>
                {status.ok ? '✅ ' : '❌ '}{status.msg}
              </p>
            )}
          </div>

          {/* RLS proof note */}
          {status?.ok && (
            <div className="rounded-lg bg-indigo-50 p-3 text-xs text-indigo-700 space-y-1">
              <p className="font-semibold">🔍 RLS Proof — switch roles to verify:</p>
              <ul className="list-disc list-inside space-y-0.5 text-indigo-600">
                <li><strong>Guest</strong>: cannot see this recipe</li>
                <li><strong>Member</strong>: cannot see this recipe (not public)</li>
                <li><strong>Creator (you)</strong>: visible via recipes_creator_own_read policy</li>
                <li><strong>Admin</strong>: visible via recipes_admin_read policy (USING true)</li>
              </ul>
            </div>
          )}
        </form>
      )}
    </section>
  );
}
