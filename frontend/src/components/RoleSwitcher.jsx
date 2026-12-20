/**
 * RoleSwitcher.jsx
 *
 * Fixed top navigation bar.  Switching role re-runs every pending query so
 * RLS row/column isolation is immediately visible.
 *
 * Visual affordances:
 *   • Each role has a distinct colour.
 *   • A "RLS active" banner underneath explains what the current role can see.
 */

const ROLES = [
  {
    id: 'guest',
    label: 'Guest',
    icon: '👤',
    color: 'bg-gray-500 text-white ring-gray-400',
    idle: 'bg-gray-100 text-gray-600 ring-gray-200 hover:bg-gray-200',
    description: 'Anonymous — public recipes only, restricted columns',
    requiresId: false,
  },
  {
    id: 'member',
    label: 'Member',
    icon: '🙋',
    color: 'bg-blue-600 text-white ring-blue-500',
    idle: 'bg-blue-50 text-blue-700 ring-blue-200 hover:bg-blue-100',
    description: 'Sees all public recipes with full columns + favorites',
    requiresId: true,
    defaultId: '99998',
  },
  {
    id: 'creator',
    label: 'Creator',
    icon: '✍️',
    color: 'bg-purple-600 text-white ring-purple-500',
    idle: 'bg-purple-50 text-purple-700 ring-purple-200 hover:bg-purple-100',
    description: 'Public recipes + own private/draft recipes + can create',
    requiresId: true,
    defaultId: '1',
  },
  {
    id: 'admin',
    label: 'Admin',
    icon: '🛡️',
    color: 'bg-red-600 text-white ring-red-500',
    idle: 'bg-red-50 text-red-700 ring-red-200 hover:bg-red-100',
    description: 'Sees ALL recipes (all visibilities, all columns)',
    requiresId: true,
    defaultId: '99999',
  },
];

export default function RoleSwitcher({ role, userId, onRoleChange, onUserIdChange }) {
  const active = ROLES.find((r) => r.id === role) ?? ROLES[0];

  function handleSwitch(r) {
    onRoleChange(r.id);
    if (r.requiresId && !userId) onUserIdChange(r.defaultId);
    if (!r.requiresId) onUserIdChange('');
  }

  return (
    <header className="sticky top-0 z-40 border-b border-gray-200 bg-white/95 backdrop-blur">
      {/* Main bar */}
      <div className="mx-auto flex max-w-7xl items-center gap-4 px-4 py-2.5">
        <div className="flex items-center gap-2 text-lg font-bold tracking-tight text-gray-900">
          <span>🍳</span>
          <span>Culinary DB</span>
          <span className="ml-1 rounded bg-indigo-100 px-1.5 py-0.5 text-xs font-medium text-indigo-700">
            Live Demo
          </span>
        </div>

        {/* Role buttons */}
        <nav className="flex items-center gap-1.5 ml-auto">
          {ROLES.map((r) => (
            <button
              key={r.id}
              onClick={() => handleSwitch(r)}
              className={`btn ring-1 ${role === r.id ? r.color : r.idle} transition-all duration-150`}
            >
              <span>{r.icon}</span>
              {r.label}
            </button>
          ))}
        </nav>

        {/* User ID input (shows for roles that need it) */}
        {active.requiresId && (
          <div className="flex items-center gap-2">
            <span className="text-xs text-gray-500 whitespace-nowrap">User ID</span>
            <input
              type="number"
              value={userId}
              onChange={(e) => onUserIdChange(e.target.value)}
              className="input w-24 py-1 text-xs"
              placeholder={active.defaultId}
            />
          </div>
        )}
      </div>

      {/* RLS description banner */}
      <div
        className={`flex items-center gap-2 px-4 py-1 text-xs font-medium ${active.color} bg-opacity-10`}
        style={{ background: 'transparent' }}
      >
        <span className="opacity-70">PostgreSQL RLS:</span>
        <span>{active.description}</span>
        {active.requiresId && (
          <span className="ml-auto opacity-60">
            app.user_id = {userId || active.defaultId}
          </span>
        )}
      </div>
    </header>
  );
}
