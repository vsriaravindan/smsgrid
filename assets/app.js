/* app.js — shell: boot, routing, left rail, chrome, keyboard, health. */

import { checkHealth, get, put } from './api.js';
import {
  applyTheme,
  cachedSettings,
  cacheSettings,
  CATEGORIES,
  notify,
  readDensity,
  readTheme,
  resolveTheme,
  saveDensity,
  saveTheme,
  setBackend,
  state,
  subscribe,
  touchSync,
  absorbStats,
} from './state.js';
import { icon, iconBtn, h, toast, toastError, clear } from './ui.js';

import renderInbox from './views/inbox.js';
import renderCodes from './views/codes.js';
import renderMoney from './views/money.js';
import renderReminders from './views/reminders.js';
import renderOrders from './views/orders.js';
import renderRules from './views/rules.js';
import renderSettings from './views/settings.js';
import renderSearch from './views/search.js';

const viewEl = document.getElementById('view');
const railNav = document.getElementById('rail-nav');
const railFoot = document.getElementById('rail-foot');
const rail = document.getElementById('rail');
const scrim = document.getElementById('rail-scrim');
const tabbar = document.getElementById('tabbar');
const boot = document.getElementById('boot');
const searchForm = document.getElementById('search-form');
const searchInput = document.getElementById('search-input');
const searchClear = document.getElementById('search-clear');
const offlineBanner = document.getElementById('offline-banner');
const backendBanner = document.getElementById('backend-banner');
const backendText = document.getElementById('backend-banner-text');
const helpDialog = document.getElementById('help-dialog');

const NAV = [
  { group: 'Mailbox' },
  { id: 'inbox', label: 'All messages', icon: 'i-inbox', href: '#/', count: 'all' },
  { id: 'personal', label: 'Personal', icon: 'i-mail', href: '#/?cat=personal', count: 'personal', dot: 'personal' },
  { id: 'transaction', label: 'Transactions', icon: 'i-wallet', href: '#/?cat=transaction', count: 'transaction', dot: 'transaction' },
  { id: 'order', label: 'Orders', icon: 'i-package', href: '#/?cat=order', count: 'order', dot: 'order' },
  { id: 'promotion', label: 'Promotions', icon: 'i-tag', href: '#/?cat=promotion', count: 'promotion', dot: 'promotion' },
  { id: 'spam', label: 'Spam', icon: 'i-shield', href: '#/?cat=spam', count: 'spam', dot: 'spam' },
  { id: 'starred', label: 'Starred', icon: 'i-star', href: '#/?starred=1', count: 'starred' },
  { group: 'Tools' },
  { id: 'codes', label: 'Codes', icon: 'i-code', href: '#/codes', count: 'codes' },
  { id: 'money', label: 'Money', icon: 'i-wallet', href: '#/money' },
  { id: 'reminders', label: 'Reminders', icon: 'i-bell', href: '#/reminders', count: 'reminders' },
  { id: 'tracking', label: 'Tracking', icon: 'i-package', href: '#/orders', count: 'orders' },
  { group: 'Setup' },
  { id: 'rules', label: 'Rules', icon: 'i-sliders', href: '#/rules' },
  { id: 'settings', label: 'Settings', icon: 'i-settings', href: '#/settings' },
];

const VIEWS = {
  inbox: renderInbox,
  conversation: renderInbox,
  codes: renderCodes,
  money: renderMoney,
  reminders: renderReminders,
  orders: renderOrders,
  rules: renderRules,
  settings: renderSettings,
  search: renderSearch,
};

/* ---------------- routing ---------------- */

export function parseHash(hash = location.hash || '#/') {
  const raw = hash.replace(/^#/, '') || '/';
  const [pathPart, queryPart] = raw.split('?');
  const segments = pathPart.split('/').filter(Boolean);
  const query = Object.fromEntries(new URLSearchParams(queryPart || ''));
  if (segments.length === 0) return { name: 'inbox', params: {}, query };
  const head = segments[0];
  if (head === 'c' && segments[1]) return { name: 'conversation', params: { id: Number(segments[1]) }, query };
  if (head === 'search') return { name: 'search', params: {}, query };
  if (VIEWS[head] && head !== 'conversation') return { name: head, params: {}, query };
  return { name: 'inbox', params: {}, query };
}

export function navigate(to) {
  const target = to.startsWith('#') ? to : `#${to}`;
  if (location.hash === target) {
    route();
    return;
  }
  location.hash = target;
}

let currentCleanup = null;
let routeToken = 0;

async function route() {
  const parsed = parseHash();
  state.route = parsed;
  const token = ++routeToken;

  if (typeof currentCleanup === 'function') {
    try {
      currentCleanup();
    } catch (err) {
      console.error(err);
    }
    currentCleanup = null;
  }

  if (!state.backendUp) {
    clear(viewEl);
    viewEl.append(backendDownPane());
    paintRail();
    return;
  }

  const render = VIEWS[parsed.name] || VIEWS.inbox;
  const ctx = {
    navigate,
    route: parsed,
    token,
    isCurrent: () => token === routeToken,
    refreshShell,
  };
  try {
    clear(viewEl);
    const cleanup = await render(viewEl, ctx);
    if (typeof cleanup === 'function') currentCleanup = cleanup;
  } catch (err) {
    console.error('route render failed', err);
    clear(viewEl);
    viewEl.append(h('div', { class: 'page' }, h('div', { class: 'empty is-page' },
      h('p', { class: 'empty-title', text: 'This page failed to render' }),
      h('p', { class: 'empty-text', text: err?.message || 'Unknown error' }),
      h('div', { class: 'empty-actions' }, h('button', {
        class: 'btn btn-primary', type: 'button', text: 'Reload page', onclick: () => location.reload(),
      })),
    )));
    toastError(err, 'This page failed to render.');
  }
  paintRail();
  paintTabbar();
  updateSearchInput();
  if (parsed.name !== 'search') viewEl.querySelector('h1, .list-title')?.setAttribute('tabindex', '-1');
}

function backendDownPane() {
  const pane = h('div', { class: 'offline-pane' });
  const art = h('div', { class: 'empty-art', 'aria-hidden': 'true' });
  const mark = h('span', { class: 'brand-mark' });
  mark.append(h('span'), h('span'), h('span'), h('span'));
  art.append(mark);
  pane.append(
    art,
    h('p', { class: 'empty-title', text: 'The SMSGrid service is not running' }),
    h('p', { class: 'empty-text', text: 'This UI talks to a local Python service for your messages. Start it in a terminal where the app is checked out:' }),
    h('code', { text: '.venv/bin/python -m smsgrid serve --port 8099' }),
    h('p', { class: 'empty-text', text: 'Then reload this page. Nothing is shown until the service answers, because SMSGrid never invents messages.' }),
    h('div', { class: 'empty-actions' },
      h('button', { class: 'btn btn-primary', type: 'button', text: 'Retry connection', onclick: () => bootSequence({ silent: false }) }),
      h('button', {
        class: 'btn',
        type: 'button',
        text: 'Check again in 5s',
        onclick: async (event) => {
          const btn = event.currentTarget;
          btn.disabled = true;
          btn.textContent = 'Waiting…';
          await new Promise((r) => setTimeout(r, 5000));
          btn.disabled = false;
          btn.textContent = 'Check again in 5s';
          bootSequence({ silent: true });
        },
      }),
    ),
    state.backendError ? h('p', { class: 'section-note', text: state.backendError }) : null,
  );
  return pane;
}

/* ---------------- rail ---------------- */

function paintRail() {
  clear(railNav);
  const counts = state.counts;
  const byCat = counts.by_category || {};
  for (const entry of NAV) {
    if (entry.group) {
      railNav.append(h('div', { class: 'rail-group', text: entry.group }));
      continue;
    }
    const item = h('a', { class: 'nav-item', href: entry.href, dataset: { nav: entry.id } });
    if (entry.dot) {
      item.append(h('span', { class: 'nav-cat-dot', style: { '--c': `var(--${entry.dot})` }, 'aria-hidden': 'true' }));
    } else {
      item.append(icon(entry.icon, 'nav-icon'));
    }
    item.append(h('span', { class: 'nav-label', text: entry.label }));
    const count = railCount(entry, counts, byCat);
    if (count !== null) {
      item.append(h('span', { class: `nav-count${entry.id === 'inbox' && counts.unread ? ' is-hot' : ''}`, text: count }));
    }
    railNav.append(item);
  }
  paintActive();
  paintRailFoot();
}

function railCount(entry, counts, byCat) {
  switch (entry.count) {
    case 'all':
      return counts.unread ? String(counts.unread) : null;
    case 'starred':
      return counts.starred ? String(counts.starred) : null;
    case 'codes':
      return counts.codes ? String(counts.codes) : null;
    case 'reminders':
      return counts.reminders ? String(counts.reminders) : null;
    case 'orders':
      return counts.orders ? String(counts.orders) : null;
    default:
      if (!entry.count) return null;
      return byCat[entry.count] ? String(byCat[entry.count]) : null;
  }
}

function paintActive() {
  const { name, query } = state.route;
  let activeId = name;
  if (name === 'inbox' || name === 'conversation') activeId = query.cat || (query.starred ? 'starred' : 'inbox');
  for (const link of railNav.querySelectorAll('.nav-item')) {
    const id = link.dataset.nav;
    const matches = id === activeId || (activeId === 'inbox' && id === 'inbox');
    link.classList.toggle('is-active', matches);
    if (matches) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
}

function paintRailFoot() {
  clear(railFoot);
  const status = h('div', { class: `rail-status${state.backendUp ? '' : ' is-down'}` });
  status.append(h('span', { class: 'dot', 'aria-hidden': 'true' }));
  status.append(h('span', {
    text: state.backendUp
      ? state.lastSync
        ? `Local · synced ${new Date(state.lastSync).toLocaleTimeString('en-IN', { hour: 'numeric', minute: '2-digit' })}`
        : 'Local · connected'
      : 'Service offline',
  }));
  railFoot.append(status);
  railFoot.append(h('button', {
    type: 'button',
    class: 'nav-item',
    onclick: () => helpDialog.showModal(),
  }, icon('i-command', 'nav-icon'), h('span', { class: 'nav-label', text: 'Keyboard shortcuts' })));
}

function paintTabbar() {
  const { name, query } = state.route;
  let active = name;
  if (name === 'conversation') active = 'inbox';
  if (query && (query.cat || query.starred)) active = 'inbox';
  for (const link of tabbar.querySelectorAll('[data-tab]')) {
    link.classList.toggle('is-active', link.dataset.tab === active);
  }
}

function updateSearchInput() {
  const value = state.route.name === 'search' ? state.route.query.q || '' : '';
  if (document.activeElement !== searchInput) searchInput.value = value;
  searchClear.hidden = !searchInput.value;
}

function openRail(open) {
  rail.classList.toggle('is-open', open);
  scrim.hidden = !open;
  document.getElementById('menu-btn').setAttribute('aria-expanded', String(open));
  if (open) rail.querySelector('.nav-item')?.focus();
}

/* ---------------- boot ---------------- */

let booted = false;

async function bootSequence({ silent = false } = {}) {
  const health = await checkHealth();
  if (!silent && !booted) {
    setBackend(health.ok, health.error, health.version);
  } else {
    setBackend(health.ok, health.error, health.version);
  }
  backendBanner.hidden = health.ok;
  if (!health.ok) {
    backendText.textContent = `The SMSGrid service is not reachable. ${health.error || ''}`.trim();
  }
  if (health.ok) {
    if (health.counts) {
      state.counts = {
        ...state.counts,
        all: Number(health.counts.messages || 0),
        by_category: state.counts.by_category,
      };
    }
    await loadSettings();
    refreshShell({ quiet: true });
    touchSync();
  }
  if (!booted) {
    booted = true;
    boot.classList.add('is-gone');
    setTimeout(() => boot.remove(), 400);
  }
  await route();
}

async function loadSettings() {
  try {
    const settings = await get('/settings', { timeout: 6000 });
    if (settings && typeof settings === 'object') {
      state.settings = { ...state.settings, ...settings };
      state.settingsLoaded = true;
      cacheSettings(state.settings);
      const theme = state.settings.theme || readTheme();
      applyTheme(theme, state.settings.density || readDensity());
      if (theme !== 'system') document.documentElement.dataset.themePref = theme;
    }
  } catch {
    const cached = cachedSettings();
    if (cached) state.settings = { ...state.settings, ...cached };
  }
}

/** Refresh rail counts and open-code/reminder/order badges. */
export async function refreshShell({ quiet = false } = {}) {
  if (!state.backendUp) return;
  try {
    const [stats, codes, reminders, orders] = await Promise.all([
      get('/stats', { timeout: 8000 }).catch(() => null),
      get('/codes?active=true', { timeout: 8000 }).catch(() => null),
      get('/reminders?status=pending', { timeout: 8000 }).catch(() => null),
      get('/orders', { timeout: 8000 }).catch(() => null),
    ]);
    const items = (res) => (Array.isArray(res?.items) ? res.items : []);
    if (stats) absorbStats(stats);
    const codesLeft = items(codes).filter((c) => c.active !== false && !c.used).length;
    // Reminders that are still pending and not overdue beyond a day count as "upcoming".
    const pending = items(reminders).filter((r) => r.status !== 'done').length;
    const activeOrders = items(orders).filter((o) => o.status !== 'delivered').length;
    state.counts = { ...state.counts, codes: codesLeft, reminders: pending, orders: activeOrders };
    touchSync();
    paintRail();
    if (!quiet && state.route.name === 'inbox') {
      /* the inbox repaints itself through its own refresh */
    }
  } catch (err) {
    if (!quiet) console.warn('shell refresh failed', err);
  }
}

/* ---------------- keyboard ---------------- */

let gPressed = false;
let gTimer = 0;

function isEditable(target) {
  if (!target) return false;
  const tag = target.tagName;
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || target.isContentEditable;
}

function currentDispatch() {
  const handler = window.__smsgridKeys;
  return handler;
}

function installKeyboard() {
  document.addEventListener('keydown', (event) => {
    const editable = isEditable(event.target);
    if (event.key === '/' && !editable && !event.metaKey && !event.ctrlKey) {
      event.preventDefault();
      searchInput.focus();
      searchInput.select();
      return;
    }
    if (event.key === '?' && !editable && !event.metaKey && !event.ctrlKey && !event.altKey) {
      event.preventDefault();
      if (helpDialog.open) helpDialog.close();
      else helpDialog.showModal();
      return;
    }
    if (event.key === 'Escape') {
      if (helpDialog.open) return;
      const openPop = document.querySelector('.popover');
      if (openPop) {
        openPop.remove();
        return;
      }
      if (rail.classList.contains('is-open')) {
        openRail(false);
        return;
      }
      if (document.activeElement === searchInput && searchInput.value) {
        searchInput.value = '';
        searchClear.hidden = true;
        return;
      }
      if (state.route.name === 'search') {
        navigate('/');
        return;
      }
      if (state.route.name === 'conversation') {
        navigate(state.route.query.returnTo ? `/${state.route.query.returnTo}` : '/');
        return;
      }
    }
    if (editable || event.metaKey || event.ctrlKey || event.altKey) return;

    const handler = currentDispatch();
    if (!handler) return;

    if (gPressed) {
      const map = { i: '/', c: '/codes', m: '/money', r: '/reminders', o: '/orders', s: '/settings' };
      const target = map[event.key.toLowerCase()];
      if (target) {
        event.preventDefault();
        gPressed = false;
        clearTimeout(gTimer);
        navigate(target);
      }
      return;
    }
    if (event.key === 'g') {
      gPressed = true;
      clearTimeout(gTimer);
      gTimer = setTimeout(() => { gPressed = false; }, 1200);
      return;
    }
    if (typeof handler === 'function') handler(event);
  });
}

/* ---------------- chrome wiring ---------------- */

const searchDebounced = (() => {
  let timer = 0;
  return (value) => {
    clearTimeout(timer);
    if (!value) {
      navigate('/');
      return;
    }
    timer = setTimeout(() => {
      if (state.route.name === 'search') {
        navigate(`/search?q=${encodeURIComponent(value)}`);
      } else {
        navigate(`/search?q=${encodeURIComponent(value)}`);
      }
    }, 200);
  };
})();

searchForm.addEventListener('submit', (event) => {
  event.preventDefault();
  const value = searchInput.value.trim();
  if (value) navigate(`/search?q=${encodeURIComponent(value)}`);
});

searchInput.addEventListener('input', () => {
  searchClear.hidden = !searchInput.value;
  searchDebounced(searchInput.value.trim());
});

searchClear.addEventListener('click', () => {
  searchInput.value = '';
  searchClear.hidden = true;
  searchInput.focus();
  navigate('/');
});

document.getElementById('menu-btn').addEventListener('click', () => openRail(!rail.classList.contains('is-open')));
scrim.addEventListener('click', () => openRail(false));
document.getElementById('tab-more').addEventListener('click', () => openRail(true));
document.getElementById('help-btn').addEventListener('click', () => helpDialog.showModal());
document.getElementById('backend-retry').addEventListener('click', () => bootSequence({ silent: false }));

const themeBtn = document.getElementById('theme-btn');
themeBtn.addEventListener('click', async () => {
  const next = resolveTheme(readTheme()) === 'dark' ? 'light' : 'dark';
  saveTheme(next);
  paintThemeBtn();
  state.settings = { ...state.settings, theme: next };
  cacheSettings(state.settings);
  if (state.backendUp) {
    try {
      await put('/settings', { ...state.settings, theme: next });
    } catch {
      /* local preference already applied; the server copy is best-effort */
    }
  }
});

function paintThemeBtn() {
  const resolved = resolveTheme(readTheme());
  clear(themeBtn);
  themeBtn.append(icon(resolved === 'dark' ? 'i-moon' : 'i-sun'));
  themeBtn.setAttribute('aria-label', `Switch to ${resolved === 'dark' ? 'light' : 'dark'} theme`);
}

/* ---------------- offline / install ---------------- */

window.addEventListener('online', () => {
  offlineBanner.hidden = true;
  toast('Back online.', 'ok', { ttl: 2000 });
  bootSequence({ silent: true });
});
window.addEventListener('offline', () => {
  offlineBanner.hidden = false;
});
offlineBanner.hidden = navigator.onLine;

let installPrompt = null;
const installBtn = document.getElementById('install-btn');
window.addEventListener('beforeinstallprompt', (event) => {
  event.preventDefault();
  installPrompt = event;
  installBtn.hidden = false;
});
installBtn.addEventListener('click', async () => {
  if (!installPrompt) return;
  installPrompt.prompt();
  const choice = await installPrompt.userChoice;
  if (choice.outcome === 'accepted') toast('SMSGrid installed.', 'ok');
  installPrompt = null;
  installBtn.hidden = true;
});
window.addEventListener('appinstalled', () => {
  installBtn.hidden = true;
  toast('SMSGrid installed. It opens offline from here on.', 'ok');
});

/* ---------------- start ---------------- */

applyTheme(readTheme(), readDensity());
paintThemeBtn();
paintRail();
paintTabbar();
installKeyboard();

window.addEventListener('hashchange', () => {
  route();
  if (rail.classList.contains('is-open')) openRail(false);
});

document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible' && state.backendUp) refreshShell({ quiet: true });
});

window.matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => {
  if (readTheme() === 'system') {
    applyTheme('system', readDensity());
    paintThemeBtn();
  }
});

subscribe((reason) => {
  if (reason === 'counts') {
    paintRail();
    paintTabbar();
  }
});

if ('serviceWorker' in navigator) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/sw.js').catch(() => {
      /* offline shell is a nicety; a failure must not break the app */
    });
  });
}

window.__smsgridNavigate = navigate;
window.__smsgridRefresh = refreshShell;
window.__smsgridToast = toast;

bootSequence();
