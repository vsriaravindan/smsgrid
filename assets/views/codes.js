/* views/codes.js — active one-time codes, big digits, countdown, mark used. */

import { get, post } from '../api.js';
import { state } from '../state.js';
import {
  h, icon, iconBtn, clear, countdown, absoluteTime, copyText, toast, toastError,
  emptyState, skeletonCard, plural, debounce,
} from '../ui.js';

const PURPOSES = [
  { id: '', label: 'All' },
  { id: 'otp', label: 'Login' },
  { id: 'verification', label: 'Verification' },
  { id: 'payment', label: 'Payment' },
  { id: 'other', label: 'Other' },
];

const timers = new Set();

export default async function renderCodes(root) {
  const page = h('div', { class: 'page module-page' });
  root.append(page);

  const head = h('div', { class: 'page-head' });
  const titles = h('div', {});
  titles.append(h('h1', { class: 'page-title', text: 'Codes' }));
  titles.append(h('p', { class: 'page-sub', text: 'One-time codes pulled out of your texts, with the time left on each. Copying is one tap; nothing here is sent anywhere.' }));
  head.append(titles);
  const actions = h('div', { class: 'page-actions' });
  actions.append(h('button', {
    type: 'button', class: 'btn', text: 'Refresh',
    onclick: () => load({ quiet: false }),
  }));
  head.append(actions);
  page.append(head);

  const toolbar = h('div', { class: 'table-tools' });
  const chips = h('div', { class: 'chips', style: { marginTop: '0' } });
  const filterState = { purpose: '', showUsed: false };
  const chipNodes = new Map();
  for (const purpose of PURPOSES) {
    const chip = h('button', {
      type: 'button', class: 'chip', text: purpose.label,
      'aria-pressed': String(purpose.id === ''),
      onclick: () => {
        filterState.purpose = purpose.id;
        for (const [id, node] of chipNodes) {
          node.classList.toggle('is-active', id === purpose.id);
          node.setAttribute('aria-pressed', String(id === purpose.id));
        }
        paint();
      },
    });
    if (!purpose.id) chip.classList.add('is-active');
    chipNodes.set(purpose.id, chip);
    chips.append(chip);
  }
  const usedChip = h('button', {
    type: 'button', class: 'chip',
    'aria-pressed': 'false',
    onclick: () => {
      filterState.showUsed = !filterState.showUsed;
      usedChip.classList.toggle('is-active', filterState.showUsed);
      usedChip.setAttribute('aria-pressed', String(filterState.showUsed));
      paint();
    },
  }, h('span', { text: 'Include used' }));
  chips.append(usedChip);
  toolbar.append(chips);
  page.append(toolbar);

  const grid = h('div', { class: 'codes-grid' });
  page.append(grid);

  let items = [];
  let loading = false;

  async function load({ quiet = false } = {}) {
    if (loading) return;
    loading = true;
    if (!quiet) {
      grid.replaceChildren(skeletonCard(150), skeletonCard(150), skeletonCard(150), skeletonCard(150));
    }
    try {
      const params = filterState.showUsed ? '?active=false' : '?active=true';
      const data = await get(`/codes${params}`);
      items = Array.isArray(data?.items) ? data.items : [];
      paint();
      state.counts = { ...state.counts, codes: items.filter((c) => c.active !== false && !c.used).length };
    } catch (err) {
      clear(grid);
      grid.append(emptyState({
        iconName: 'i-alert',
        title: 'Could not load codes',
        text: err.message || 'The service did not answer.',
        actions: [{ label: 'Try again', primary: true, onClick: () => load() }],
      }));
      toastError(err, 'Could not load codes.');
    } finally {
      loading = false;
    }
  }

  function paint() {
    clear(grid);
    let list = items;
    if (filterState.purpose) list = list.filter((c) => (c.purpose || 'other') === filterState.purpose);
    if (!filterState.showUsed) list = list.filter((c) => !c.used);
    if (!list.length) {
      grid.append(emptyState({
        iconName: 'i-code',
        brand: false,
        title: items.length ? 'No codes in this filter' : 'No codes yet',
        text: items.length
          ? 'Try a different purpose, or include codes you already used.'
          : 'Codes appear here the moment an SMS containing an OTP arrives — with a live countdown and one-tap copy.',
        className: 'is-page',
        actions: filterState.purpose || filterState.showUsed
          ? [{ label: 'Clear filter', onClick: () => {
            filterState.purpose = '';
            filterState.showUsed = false;
            chipNodes.get('')?.classList.add('is-active');
            usedChip.classList.remove('is-active');
            paint();
          } }]
          : [{ label: 'Open inbox', href: '#/' }],
      }));
      return;
    }
    const now = Date.now();
    const sorted = list.slice().sort((a, b) => {
      const aExp = Number(a.expires_at) || 0;
      const bExp = Number(b.expires_at) || 0;
      const aAlive = aExp > now ? 0 : 1;
      const bAlive = bExp > now ? 0 : 1;
      if (aAlive !== bAlive) return aAlive - bAlive;
      return aExp - bExp;
    });
    for (const code of sorted) grid.append(buildCard(code));
  }

  function buildCard(code) {
    const card = h('article', {
      class: `card code-card${code.used ? ' is-used' : ''}${Number(code.expires_at) && Number(code.expires_at) < Date.now() ? ' is-expired' : ''}`,
      'aria-label': `${code.purpose || 'verification'} code ${code.code}`,
    });
    const top = h('div', { class: 'code-card-top' });
    top.append(h('span', { class: 'code-purpose', text: code.purpose || 'other' }));
    if (code.used) top.append(h('span', { class: 'pill pill-muted', text: 'Used' }));
    card.append(top);

    const digits = h('button', {
      type: 'button',
      class: 'code-digits',
      title: 'Copy this code',
      onclick: () => copyText(code.code, `Code ${code.code} copied`),
    });
    digits.append(h('span', { text: code.code }));
    digits.append(icon('i-copy'));
    card.append(digits);

    if (code.snippet) card.append(h('p', { class: 'code-snippet', text: code.snippet }));

    const foot = h('div', { class: 'code-foot' });
    foot.append(h('span', { class: 'code-sender mono', text: code.sender || '' }));
    card.append(foot);

    const timer = h('span', { class: 'otp-timer' });
    foot.prepend(timer);

    const tick = () => {
      const expires = Number(code.expires_at) || 0;
      if (code.used) {
        timer.replaceChildren(icon('i-check'), h('span', { text: 'Used' }));
        timer.classList.remove('is-urgent');
        return false;
      }
      if (!expires) {
        timer.replaceChildren(h('span', { text: 'No expiry stated' }));
        return false;
      }
      const left = expires - Date.now();
      if (left <= 0) {
        timer.replaceChildren(icon('i-clock'), h('span', { text: 'Expired' }));
        timer.classList.add('is-urgent');
        digits.querySelector('span').style.textDecoration = 'line-through 1.5px';
        card.classList.add('is-expired');
        return false;
      }
      timer.replaceChildren(icon('i-clock'), h('span', { class: 'num', text: `${countdown(expires)} left` }));
      timer.classList.toggle('is-urgent', left < 60000);
      return true;
    };
    const alive = tick();
    if (alive) {
      const interval = setInterval(() => {
        if (!tick() || !card.isConnected) {
          clearInterval(interval);
          timers.delete(interval);
        }
      }, 1000);
      timers.add(interval);
    }

    const markBtn = h('button', {
      type: 'button',
      class: 'btn btn-sm',
      text: 'Mark used',
      disabled: Boolean(code.used),
      onclick: async () => {
        markBtn.disabled = true;
        markBtn.setAttribute('aria-busy', 'true');
        try {
          await post(`/codes/${code.id}/used`, {});
          code.used = true;
          card.classList.add('is-used');
          toast('Marked as used.', 'ok', { ttl: 1800 });
          state.counts = { ...state.counts, codes: Math.max(0, (state.counts.codes || 0) - 1) };
          paint();
        } catch (err) {
          markBtn.disabled = false;
          markBtn.removeAttribute('aria-busy');
          toastError(err, 'Could not mark that code used.');
        }
      },
    });
    foot.append(markBtn);
    card.append(h('span', { class: 'section-note', title: absoluteTime(code.expires_at), text: code.expires_at ? `Expires ${absoluteTime(code.expires_at)}` : '' }));
    return card;
  }

  await load();
  return () => {
    for (const timer of timers) clearInterval(timer);
    timers.clear();
  };
}
