/* views/search.js — full-text results with highlighted matches. */

import { get, qs } from '../api.js';
import { state } from '../state.js';
import {
  h, icon, clear, avatar, catChip, relativeTime, absoluteTime, money, senderName,
  emptyState, skeletonRows, toastError, escapeHtml, plural,
} from '../ui.js';

export default async function renderSearch(root, ctx) {
  const q = (ctx.route.query.q || '').trim();
  const page = h('div', { class: 'page module-page' });
  root.append(page);

  const head = h('div', { class: 'page-head' });
  const titles = h('div', {});
  titles.append(h('h1', { class: 'page-title', text: q ? `Results for “${q}”` : 'Search' }));
  const sub = h('p', { class: 'page-sub' });
  titles.append(sub);
  head.append(titles);
  page.append(head);

  const results = h('div', { class: 'card', style: { overflow: 'hidden' } });
  page.append(results);

  if (!q) {
    results.style.border = '0';
    results.style.boxShadow = 'none';
    results.replaceWith(emptyState({
      iconName: 'i-search',
      title: 'Search every message',
      text: 'Full-text search covers message bodies, senders and conversation names. Try “swiggy”, “debited”, “OTP” or an amount.',
      className: 'is-page',
    }));
    return;
  }

  results.replaceChildren(skeletonRows(7));
  sub.textContent = 'Searching…';

  try {
    const data = await get(`/search${qs({ q, limit: 50 })}`);
    const items = Array.isArray(data?.items) ? data.items : [];
    const total = Number(data?.total ?? items.length);
    const took = Number(data?.took_ms ?? 0);
    sub.textContent = items.length
      ? `${plural(total, 'message')}${took ? ` · ${took.toFixed(1)} ms` : ''}`
      : 'No matches.';
    clear(results);
    if (!items.length) {
      results.style.border = '0';
      results.style.boxShadow = 'none';
      results.append(emptyState({
        iconName: 'i-search',
        title: 'Nothing matched',
        text: `No message contains “${q}”. Search is literal text plus sender and thread names; try a shorter word.`,
        actions: [{ label: 'Back to inbox', href: '#/' }],
      }));
      return;
    }
    results.style.border = '';
    results.style.boxShadow = '';
    for (const msg of items) results.append(buildResult(msg, q));
  } catch (err) {
    clear(results);
    results.append(emptyState({
      iconName: 'i-alert',
      title: 'Search failed',
      text: err.message || 'The service did not answer.',
      actions: [{ label: 'Try again', onClick: () => ctx.navigate(`/search?q=${encodeURIComponent(q)}`) }],
    }));
    toastError(err, 'Search failed.');
  }

  function buildResult(msg, term) {
    const row = h('div', {
      class: 'row',
      tabindex: '0',
      style: { gridTemplateColumns: '38px minmax(0, 1fr)' },
      onclick: () => ctx.navigate(`/c/${msg.thread_id || msg.id}`),
      onkeydown: (event) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          ctx.navigate(`/c/${msg.thread_id || msg.id}`);
        }
      },
    });
    row.append(avatar(msg.thread_name || senderName(msg), msg.sender));
    const main = h('div', { class: 'row-main' });
    const top = h('div', { class: 'row-top' });
    top.append(h('span', { class: 'row-sender', text: msg.thread_name || senderName(msg) }));
    top.append(h('time', { class: 'row-time', title: absoluteTime(msg.received_at), text: relativeTime(msg.received_at) }));
    main.append(top);
    const snippet = h('div', { class: 'row-snippet', style: { whiteSpace: 'normal' } });
    snippet.innerHTML = highlight(msg.body || '', term);
    main.append(snippet);
    const meta = h('div', { class: 'row-meta' });
    if (msg.category) meta.append(catChip(msg.category));
    if (msg.amount) meta.append(h('span', { class: 'pill pill-amount', text: money(msg.amount) }));
    if (msg.has_code) meta.append(h('span', { class: 'pill pill-code', text: 'OTP' }));
    if (meta.childElementCount) main.append(meta);
    row.append(main);
    return row;
  }

  function highlight(text, term) {
    const escaped = escapeHtml(text);
    if (!term) return escaped;
    const safe = term.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    try {
      return escaped.replace(new RegExp(`(${safe})`, 'gi'), '<mark style="background:color-mix(in srgb,var(--accent) 22%,transparent);color:inherit;border-radius:3px;padding:0 1px">$1</mark>');
    } catch {
      return escaped;
    }
  }
}
