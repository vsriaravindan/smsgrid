/* state.js — one small observable store. Views read from it, mutations notify. */

const THEME_KEY = 'smsgrid.theme';
const DENSITY_KEY = 'smsgrid.density';
const LAST_SYNC_KEY = 'smsgrid.lastSync';

export const CATEGORIES = [
  { id: 'personal', label: 'Personal', icon: 'i-mail' },
  { id: 'transaction', label: 'Transactions', icon: 'i-wallet', noun: 'Transactions' },
  { id: 'order', label: 'Orders', icon: 'i-package' },
  { id: 'promotion', label: 'Promotions', icon: 'i-tag' },
  { id: 'spam', label: 'Spam', icon: 'i-shield' },
];

export const CATEGORY_LABEL = {
  personal: 'Personal',
  transaction: 'Transaction',
  order: 'Order',
  promotion: 'Promotion',
  spam: 'Spam',
};

export const VERSION = '1.0.0';

const listeners = new Set();

export const state = {
  /** {ok, version, counts} once /api/health has answered */
  health: null,
  backendUp: false,
  backendError: '',
  /** server settings as last read/written */
  settings: {
    notifications: { personal: true, transaction: true, order: true, promotion: false, spam: false },
    auto_clean_days: 0,
    quiet_hours: [22, 7],
    theme: 'system',
    density: 'comfortable',
  },
  settingsLoaded: false,
  blocklist: [],
  /** live sidebar counts */
  counts: { all: 0, unread: 0, starred: 0, codes: 0, reminders: 0, orders: 0, by_category: {} },
  /** inbox view state, kept across navigation back to the list */
  inbox: { category: '', filter: '', q: '', rows: [], selected: -1, focusedId: null, total: 0 },
  activeThreadId: null,
  route: { name: 'inbox', params: {}, query: {} },
  lastSync: Number(localStorage.getItem(LAST_SYNC_KEY) || 0),
  pending: 0,
  /** message_id → active code object, filled by the inbox view */
  codesByMessage: new Map(),
  /** message_id → {classification, extracted} from POST /api/classify */
  classified: new Map(),
};

export function subscribe(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export function notify(reason = 'update') {
  for (const fn of listeners) {
    try {
      fn(reason, state);
    } catch (err) {
      console.error('state listener failed', err);
    }
  }
}

export function setBackend(up, error = '', version = '') {
  state.backendUp = up;
  state.backendError = error;
  if (up) state.health = { ...(state.health || {}), ok: true, version };
  notify('backend');
}

export function touchSync() {
  state.lastSync = Date.now();
  localStorage.setItem(LAST_SYNC_KEY, String(state.lastSync));
}

export function readTheme() {
  const stored = localStorage.getItem(THEME_KEY);
  return stored === 'light' || stored === 'dark' ? stored : 'system';
}

export function readDensity() {
  return localStorage.getItem(DENSITY_KEY) === 'compact' ? 'compact' : 'comfortable';
}

export function resolveTheme(theme) {
  if (theme === 'light' || theme === 'dark') return theme;
  return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
}

export function applyTheme(theme, density = readDensity()) {
  document.documentElement.dataset.theme = resolveTheme(theme);
  document.documentElement.dataset.density = density;
  document.documentElement.dataset.themePref = theme;
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) {
    meta.setAttribute('content', resolveTheme(theme) === 'dark' ? '#0b1017' : '#0F6CBD');
  }
}

export function saveTheme(theme) {
  localStorage.setItem(THEME_KEY, theme);
  applyTheme(theme);
}

export function saveDensity(density) {
  localStorage.setItem(DENSITY_KEY, density);
  applyTheme(readTheme(), density);
}

/** Derive the rail counts from /api/stats (plus codes count when available). */
export function absorbStats(stats) {
  if (!stats) return;
  const by = stats.by_category || {};
  const total = Object.values(by).reduce((sum, n) => sum + (Number(n) || 0), 0);
  state.counts = {
    ...state.counts,
    all: total || state.counts.all,
    unread: Number(stats.unread || 0),
    starred: Number(stats.starred || 0),
    by_category: by,
  };
  notify('counts');
}

/** Cached settings, used for the initial paint before /api/settings answers. */
export function cachedSettings() {
  try {
    const raw = localStorage.getItem('smsgrid.settings');
    if (!raw) return null;
    return JSON.parse(raw);
  } catch {
    return null;
  }
}

export function cacheSettings(settings) {
  try {
    localStorage.setItem('smsgrid.settings', JSON.stringify(settings));
  } catch {
    /* quota or private mode: settings still live on the server */
  }
}
