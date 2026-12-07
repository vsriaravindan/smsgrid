/* views/inbox.js — message list + reading pane + conversation. */

import { get, post, patch, del, qs } from '../api.js';
import { state, CATEGORY_LABEL, notify } from '../state.js';
import {
  h,
  icon,
  iconBtn,
  avatar,
  catChip,
  clear,
  money,
  relativeTime,
  absoluteTime,
  clockTime,
  senderName,
  copyText,
  countdown,
  toast,
  toastError,
  emptyState,
  skeletonRows,
  scrollIntoViewIfNeeded,
  highlightBody,
  debounce,
  popover,
  plural,
} from '../ui.js';

const FILTERS = [
  { id: '', label: 'All' },
  { id: 'unread', label: 'Unread' },
  { id: 'starred', label: 'Starred' },
  { id: 'code', label: 'Has code' },
  { id: 'money', label: 'Money' },
];

const CATEGORY_TITLE = {
  '': 'All messages',
  personal: 'Personal',
  transaction: 'Transactions',
  order: 'Orders',
  promotion: 'Promotions',
  spam: 'Spam',
  starred: 'Starred',
};

/* Timers that keep countdowns alive, cleared on navigation. */
const liveTimers = new Set();

export default async function renderInbox(root, ctx) {
  const route = ctx.route;
  const isConversation = route.name === 'conversation';

  const listPane = h('section', { class: 'pane-list', 'aria-label': 'Message list' });
  const readPane = h('section', { class: 'pane-read', 'aria-label': 'Reading pane', id: 'reading-pane' });
  const split = h('div', { class: `split${isConversation ? ' has-open' : ''}` });
  split.append(listPane, readPane);
  root.append(split);

  const inbox = state.inbox;
  const category = route.query.cat || '';
  const starredOnly = route.query.starred === '1';
  if (route.name !== 'conversation') {
    inbox.category = starredOnly ? '' : category;
  }

  let cleanupFns = [];
  const addCleanup = (fn) => cleanupFns.push(fn);

  /* ---------------- list ---------------- */
  const rowsBox = h('div', { class: 'rows', role: 'list', id: 'message-rows', tabindex: '0', 'aria-label': 'Messages' });
  const titleText = h('h1', { class: 'list-title' });
  const totalBadge = h('span', { class: 'list-total num', text: '' });
  titleText.append(h('span', { text: starredOnly ? 'Starred' : CATEGORY_TITLE[category] || 'All messages' }), totalBadge);

  const chips = h('div', { class: 'chips', role: 'toolbar', 'aria-label': 'Filters' });
  const filterInput = h('input', {
    type: 'search',
    placeholder: 'Filter by sender or text',
    'aria-label': 'Filter messages in this list',
    spellcheck: 'false',
    value: inbox.filter || '',
  });

  const head = h('div', { class: 'list-head' });
  const titleRow = h('div', { class: 'list-title-row' });
  titleRow.append(titleText);
  const listActions = h('div', { class: 'list-actions' });
  listActions.append(
    iconBtn('i-refresh', 'Reload messages', () => load({ quiet: false, keepSelection: true })),
  );
  titleRow.append(listActions);
  const filterWrap = h('div', { class: 'list-filter' });
  filterWrap.append(icon('i-filter'), filterInput);
  head.append(titleRow, filterWrap, chips);

  const foot = h('div', { class: 'list-foot' });
  listPane.append(head, rowsBox, foot);

  const chipNodes = new Map();
  for (const filter of FILTERS) {
    const chip = h('button', {
      type: 'button',
      class: 'chip',
      text: filter.label,
      'aria-pressed': String((inbox.filter || '') === filter.id && !(filter.id === 'starred' && starredOnly)),
      onclick: () => {
        inbox.filter = filter.id;
        for (const [id, node] of chipNodes) {
          const on = id === filter.id;
          node.classList.toggle('is-active', on);
          node.setAttribute('aria-pressed', String(on));
        }
        if (starredOnly && filter.id !== 'starred') {
          ctx.navigate(filter.id ? `/?f=${filter.id}` : '/');
          return;
        }
        load({ keepSelection: true });
      },
    });
    if ((inbox.filter || '') === filter.id) chip.classList.add('is-active');
    chipNodes.set(filter.id, chip);
    chips.append(chip);
  }

  const filterDebounced = debounce(() => {
    inbox.filterText = filterInput.value.trim();
    load({ keepSelection: true });
  }, 200);
  filterInput.addEventListener('input', filterDebounced);
  addCleanup(() => filterDebounced.cancel());

  /* rows state kept in state.inbox so j/k and re-entry work */
  const rowIndex = new Map(); // message id → row element
  let items = [];

  function buildQuery() {
    const filter = starredOnly ? 'starred' : inbox.filter;
    const params = { limit: 90 };
    if (category && !starredOnly) params.category = category;
    const text = (inbox.filterText || '').trim();
    if (text) params.q = text;
    if (filter === 'unread') params.unread = 1;
    else if (filter === 'starred' || starredOnly) params.starred = 1;
    return params;
  }

  async function load({ quiet = false, keepSelection = false } = {}) {
    if (!quiet) {
      clear(rowsBox);
      rowsBox.append(skeletonRows(9));
    }
    const token = ctx.token;
    try {
      const data = await get(`/messages${qs(buildQuery())}`);
      if (!ctx.isCurrent()) return;
      items = Array.isArray(data?.items) ? data.items : [];
      if (inbox.filter === 'code') items = items.filter((m) => m.has_code);
      if (inbox.filter === 'money') items = items.filter((m) => m.amount !== null && m.amount !== undefined);
      state.inbox.rows = items;
      state.inbox.total = Number(data?.total || items.length);
      totalBadge.textContent = String(state.inbox.total);
      paintRows({ keepSelection });
      paintFoot();
      if (!keepSelection) {
        inbox.focusedId = items[0]?.id ?? null;
        inbox.selected = 0;
      }
    } catch (err) {
      if (!ctx.isCurrent()) return;
      if (err.name === 'AbortError') return;
      clear(rowsBox);
      rowsBox.append(emptyState({
        iconName: 'i-alert',
        title: 'Could not load messages',
        text: err.message || 'The service did not answer.',
        actions: [{ label: 'Try again', primary: true, onClick: () => load() }],
      }));
      foot.replaceChildren();
      toastError(err, 'Could not load messages.');
    }
  }

  function paintRows({ keepSelection = false } = {}) {
    rowIndex.clear();
    rowsBox.replaceChildren();
    if (!items.length) {
      const hasFilter = Boolean(inbox.filter || (inbox.filterText || '').trim() || starredOnly || category);
      rowsBox.append(emptyState({
        brand: true,
        title: hasFilter ? 'Nothing matches that filter' : 'Your inbox is empty',
        text: hasFilter
          ? 'Try clearing the filter or the sender/starred constraint. Messages stay where they are.'
          : 'Load the demo inbox to see how SMSGrid sorts bank alerts, deliveries, offers and personal texts — or point it at a real SMS source.',
        actions: hasFilter
          ? [{
            label: 'Clear filters',
            onClick: () => {
              inbox.filter = '';
              inbox.filterText = '';
              filterInput.value = '';
              for (const [id, node] of chipNodes) {
                node.classList.toggle('is-active', id === '');
                node.setAttribute('aria-pressed', String(id === ''));
              }
              if (starredOnly || category) ctx.navigate('/');
              else load();
            },
          }]
          : [
            { label: 'Load demo inbox', primary: true, onClick: loadDemo },
            { label: 'Open settings', href: '#/settings' },
          ],
      }));
      return;
    }
    let lastDay = '';
    const frag = document.createDocumentFragment();
    items.forEach((msg, index) => {
      const day = new Date(Number(msg.received_at) || 0).toDateString();
      if (day !== lastDay) {
        lastDay = day;
        frag.append(h('div', { class: 'thread-divider', role: 'presentation', text: dayLabel(msg.received_at) }));
      }
      const row = buildRow(msg, index);
      rowIndex.set(msg.id, row);
      frag.append(row);
    });
    rowsBox.append(frag);
    if (keepSelection && inbox.focusedId && rowIndex.has(inbox.focusedId)) {
      markActive(inbox.focusedId, { scroll: false });
    }
  }

  function dayLabel(ms) {
    const value = Number(ms) || 0;
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    const day = new Date(value);
    day.setHours(0, 0, 0, 0);
    const diff = Math.round((today.getTime() - day.getTime()) / 86400000);
    if (diff === 0) return 'Today';
    if (diff === 1) return 'Yesterday';
    if (diff < 7) return day.toLocaleDateString('en-IN', { weekday: 'long' });
    return day.toLocaleDateString('en-IN', { day: 'numeric', month: 'long' });
  }

  function buildRow(msg, index) {
    const unread = !msg.read;
    const row = h('div', {
      class: `row${unread ? ' is-unread' : ''}${msg.starred ? ' is-starred' : ''}${inbox.focusedId === msg.id ? ' is-active' : ''}`,
      role: 'listitem',
      tabindex: '-1',
      dataset: { id: String(msg.id), index: String(index), thread: String(msg.thread_id || '') },
      'aria-label': `${unread ? 'Unread. ' : ''}${senderName(msg)}. ${msg.body}. ${relativeTime(msg.received_at)}`,
      onclick: (event) => {
        if (event.target.closest('button')) return;
        openThread(msg, index);
      },
    });

    row.append(avatar(senderName(msg), msg.sender));

    const main = h('div', { class: 'row-main' });
    const top = h('div', { class: 'row-top' });
    const starBtn = h('button', {
      type: 'button',
      class: `row-star${msg.starred ? ' is-on' : ''}`,
      'aria-label': msg.starred ? 'Remove star' : 'Star message',
      'aria-pressed': String(Boolean(msg.starred)),
      onclick: async (event) => {
        event.stopPropagation();
        await toggleStar(msg, starBtn, row);
      },
    });
    starBtn.append(icon('i-star'));
    top.append(
      h('span', { class: 'row-sender', text: senderName(msg) }),
      h('time', {
        class: 'row-time',
        datetime: new Date(Number(msg.received_at) || 0).toISOString(),
        title: absoluteTime(msg.received_at),
        text: relativeTime(msg.received_at),
      }),
      starBtn,
    );

    const snippet = h('div', { class: 'row-snippet', text: msg.body || '(no text)' });
    row.append(main);
    main.append(top, snippet);

    const meta = h('div', { class: 'row-meta' });
    if (msg.category) meta.append(catChip(msg.category));
    if (unread) meta.append(h('span', { class: 'dot-unread', 'aria-label': 'Unread' }));
    if (msg.has_code) {
      const code = codeFor(msg.id);
      meta.append(h('span', {
        class: 'pill pill-code',
        title: code ? `One-time code ${code.code}` : 'Contains a one-time code',
        text: code ? code.code : 'OTP',
      }));
    }
    if (msg.amount !== null && msg.amount !== undefined && Number(msg.amount) !== 0) {
      meta.append(h('span', {
        class: 'pill pill-amount',
        text: money(msg.amount, { compact: false }),
        title: `Amount mentioned in this message`,
      }));
    }
    if (msg.archived) meta.append(h('span', { class: 'pill pill-muted', text: 'Archived' }));
    if (msg.blocked) meta.append(h('span', { class: 'pill pill-danger', text: 'Blocked' }));
    if (meta.childElementCount) main.append(meta);
    return row;
  }

  function codeFor(messageId) {
    return state.codesByMessage.get(messageId) || null;
  }

  function paintFoot() {
    clear(foot);
    const shown = items.length;
    foot.append(h('span', { class: 'num', text: shown === state.inbox.total ? plural(shown, 'message') : `${shown} of ${state.inbox.total}` }));
    if (state.inbox.total > shown) {
      foot.append(h('span', { text: '· showing the newest' }));
    }
    foot.append(h('button', {
      type: 'button',
      class: 'btn btn-sm btn-ghost',
      text: 'Shortcuts',
      onclick: () => document.getElementById('help-dialog').showModal(),
    }));
  }

  function markActive(id, { scroll = true } = {}) {
    for (const row of rowsBox.querySelectorAll('.row.is-active')) row.classList.remove('is-active');
    const row = rowIndex.get(id);
    if (!row) return;
    row.classList.add('is-active');
    inbox.focusedId = id;
    if (scroll) scrollIntoViewIfNeeded(row, rowsBox);
  }

  /* ---------------- actions ---------------- */

  async function toggleStar(msg, btn, row) {
    const next = !msg.starred;
    msg.starred = next;
    btn.classList.toggle('is-on', next);
    btn.setAttribute('aria-pressed', String(next));
    btn.setAttribute('aria-label', next ? 'Remove star' : 'Star message');
    try {
      await patch(`/messages/${msg.id}`, { starred: next });
      if (next) toast('Starred.', 'ok', { ttl: 1600 });
      if (state.counts.starred !== undefined) {
        state.counts = { ...state.counts, starred: Math.max(0, (state.counts.starred || 0) + (next ? 1 : -1)) };
        notify('counts');
      }
    } catch (err) {
      msg.starred = !next;
      btn.classList.toggle('is-on', !next);
      btn.setAttribute('aria-pressed', String(!next));
      toastError(err, 'Could not update the star.');
    }
  }

  async function openThread(msg, index) {
    inbox.focusedId = msg.id;
    inbox.selected = index;
    markActive(msg.id, { scroll: false });
    const extra = new URLSearchParams(location.hash.split('?')[1] || '');
    extra.delete('cat');
    extra.delete('starred');
    extra.delete('f');
    const query = extra.toString();
    const returnTo = query ? `?${query}` : '';
    if (!msg.read) {
      patch(`/messages/${msg.id}`, { read: true }).then(() => {
        msg.read = true;
        const row = rowIndex.get(msg.id);
        if (row) {
          row.classList.remove('is-unread');
          row.querySelector('.dot-unread')?.remove();
        }
        if (state.counts.unread) {
          state.counts = { ...state.counts, unread: Math.max(0, state.counts.unread - 1) };
          notify('counts');
        }
      }).catch(() => { /* read state is cosmetic */ });
    }
    ctx.navigate(`/c/${msg.thread_id || msg.id}${returnTo ? `${returnTo}&returnTo=${encodeURIComponent(returnTo.slice(1))}` : ''}`);
  }

  async function loadDemo() {
    try {
      const res = await post('/dev/seed', { force: false });
      toast(`Loaded ${res?.seeded ?? res?.messages ?? 0} demo messages.`, 'ok');
      await load();
      window.__smsgridRefresh?.({ quiet: true });
    } catch (err) {
      toastError(err, 'Could not load demo data.');
    }
  }

  /* ---------------- reading pane ---------------- */

  function paintEmptyReadPane() {
    clear(readPane);
    readPane.append(h('div', { class: 'offline-pane' },
      (() => {
        const art = h('div', { class: 'empty-art', 'aria-hidden': 'true' });
        art.append(icon('i-mail'));
        return art;
      })(),
      h('p', { class: 'empty-title', text: 'Pick a conversation' }),
      h('p', { class: 'empty-text', text: 'Select a message to read it here. j and k move through the list, Enter opens the highlighted one.' }),
    ));
  }

  async function paintConversation(threadId, { focusMessageId = null } = {}) {
    clear(readPane);
    readPane.append(h('div', { class: 'page', style: { padding: '0' } }, h('div', { class: 'conv', style: { height: '100%' } },
      h('div', { style: { padding: '20px' } }, h('div', { class: 'sk sk-line sk-w-40', style: { height: '14px', marginBottom: '10px' } }),
        h('div', { class: 'sk sk-line sk-w-60', style: { height: '10px' } })))));
    try {
      const data = await get(`/threads/${threadId}`);
      if (!ctx.isCurrent()) return;
      const thread = data?.thread || {};
      const messages = Array.isArray(data?.messages) ? data.messages.slice().sort((a, b) => (a.received_at || 0) - (b.received_at || 0)) : [];
      renderThread(thread, messages, { focusMessageId });
    } catch (err) {
      if (!ctx.isCurrent()) return;
      clear(readPane);
      readPane.append(emptyState({
        iconName: 'i-alert',
        title: 'Could not open this conversation',
        text: err.message || 'The service did not answer.',
        actions: [{ label: 'Back to list', href: '#/' }, { label: 'Try again', primary: true, onClick: () => paintConversation(threadId, { focusMessageId }) }],
      }));
      toastError(err, 'Could not open this conversation.');
    }
  }

  function renderThread(thread, messages, { focusMessageId }) {
    clear(readPane);
    const conv = h('div', { class: 'conv' });
    const last = messages[messages.length - 1] || {};
    const name = thread.name && thread.name !== thread.address ? thread.name : senderName(last);
    const headEl = h('div', { class: 'conv-head' });
    const back = iconBtn('i-chevron-left', 'Back to list', () => {
      const params = new URLSearchParams(location.hash.split('?')[1] || '');
      params.delete('returnTo');
      const q = params.toString();
      ctx.navigate(q ? `/?${q}` : '/');
    }, { class: 'back-btn' });
    headEl.append(back);
    headEl.append(avatar(name, thread.address || last.sender, { large: true }));

    const headMain = h('div', { class: 'conv-head-main' });
    const title = h('h2', { class: 'conv-title' });
    title.append(h('span', { text: name, style: { overflow: 'hidden', textOverflow: 'ellipsis' } }));
    if (thread.category) title.append(catChip(thread.category));
    if (thread.muted) title.append(h('span', { class: 'pill pill-muted', text: 'Muted' }));
    headMain.append(title);
    const sub = h('div', { class: 'conv-sub' });
    sub.append(h('span', { class: 'mono', text: thread.address || last.sender || '' }));
    sub.append(h('span', { class: 'sep', 'aria-hidden': 'true' }));
    sub.append(h('span', { text: plural(messages.length, 'message') }));
    if (thread.unread_count) {
      sub.append(h('span', { class: 'sep', 'aria-hidden': 'true' }));
      sub.append(h('span', { text: `${thread.unread_count} unread` }));
    }
    headMain.append(sub);
    headEl.append(headMain);

    const actions = h('div', { class: 'conv-actions' });
    const starTarget = last;
    const starBtn = iconBtn(starTarget.starred ? 'i-star-filled' : 'i-star', starTarget.starred ? 'Remove star' : 'Star conversation', async () => {
      await toggleStar(starTarget, starBtn, null);
      starBtn.replaceChildren(icon(starTarget.starred ? 'i-star-filled' : 'i-star'));
      starBtn.setAttribute('aria-pressed', String(Boolean(starTarget.starred)));
    });
    starBtn.setAttribute('aria-pressed', String(Boolean(starTarget.starred)));
    actions.append(starBtn);

    actions.append(iconBtn('i-star', 'Move to category', (event) => openCategoryMenu(event.currentTarget, thread)));
    actions.append(iconBtn('i-check-circle', 'Mark unread', async () => {
      try {
        await Promise.all(messages.filter((m) => m.read).map((m) => patch(`/messages/${m.id}`, { read: false })));
        toast('Marked unread.', 'ok', { ttl: 1600 });
        window.__smsgridRefresh?.({ quiet: true });
        paintConversation(thread.id);
      } catch (err) {
        toastError(err, 'Could not mark unread.');
      }
    }));
    actions.append(iconBtn('i-archive', 'Archive conversation', async () => {
      try {
        await patch(`/threads/${thread.id}`, { archived: true });
        toast('Conversation archived.', 'ok');
        window.__smsgridRefresh?.({ quiet: true });
        ctx.navigate('/');
      } catch (err) {
        toastError(err, 'Could not archive.');
      }
    }));
    actions.append(iconBtn('i-block', 'Block this sender', () => blockSender(thread.address || last.sender)));
    headEl.append(actions);
    conv.append(headEl);

    const bubbles = h('div', { class: 'bubbles', tabindex: '0' });
    let prevDay = '';
    for (const msg of messages) {
      const day = new Date(Number(msg.received_at) || 0).toDateString();
      if (day !== prevDay) {
        prevDay = day;
        bubbles.append(h('div', { class: 'thread-divider', text: absoluteTime(msg.received_at).split(',')[0] }));
      }
      bubbles.append(buildBubble(msg, thread));
    }
    conv.append(bubbles);

    const footEl = h('div', { class: 'conv-foot' });
    footEl.append(h('div', { class: 'conv-note' },
      icon('i-shield', 'icon-sm'),
      h('span', { text: 'Read-only inbox: SMSGrid sorts and extracts from received SMS. Replies happen on your phone.' }),
    ));
    conv.append(footEl);
    readPane.append(conv);

    if (focusMessageId) {
      const target = bubbles.querySelector(`[data-mid="${focusMessageId}"]`);
      target?.scrollIntoView({ block: 'center' });
    } else {
      bubbles.scrollTop = bubbles.scrollHeight;
    }
    readPane.querySelector('.conv-title')?.setAttribute('tabindex', '-1');
  }

  function buildBubble(msg, thread) {
    const out = msg.direction === 'out';
    const wrap = h('div', { class: `bubble-wrap${out ? ' out' : ''}`, dataset: { mid: String(msg.id) } });
    if (!out) wrap.append(avatar(senderName(msg), msg.sender));
    const col = h('div', { class: 'bubble-col' });
    const bubble = h('div', { class: 'bubble' });
    bubble.innerHTML = highlightBody(msg.body || '(no text)', { code: codeFor(msg.id)?.code });
    col.append(bubble);

    // Extracted cards hang under the bubble that produced them.
    const extraction = state.classified.get(msg.id);
    const cards = extraction ? buildExtractCards(msg, extraction) : null;
    if (cards) col.append(cards);

    const meta = h('div', { class: 'bubble-meta' });
    meta.append(h('time', { title: absoluteTime(msg.received_at), text: absoluteTime(msg.received_at) }));
    if (msg.sim) meta.append(h('span', { text: `SIM ${msg.sim}` }));
    if (msg.confidence !== null && msg.confidence !== undefined) {
      meta.append(h('span', { class: 'num', text: `${Math.round(Number(msg.confidence) * 100)}% sure` }));
    }
    const tools = h('div', { class: 'bubble-tools' });
    tools.append(iconBtn('i-copy', 'Copy message text', () => copyText(msg.body || '', 'Message copied')));
    tools.append(iconBtn('i-info', 'Why this category', (event) => openWhy(event.currentTarget, msg)));
    tools.append(iconBtn('i-star', msg.starred ? 'Remove star' : 'Star', async (event) => {
      await toggleStar(msg, event.currentTarget, null);
      event.currentTarget.replaceChildren(icon(msg.starred ? 'i-star-filled' : 'i-star'));
    }));
    tools.append(iconBtn('i-trash', 'Delete message', () => deleteMessage(msg, thread)));
    meta.append(tools);
    col.append(meta);
    wrap.append(col);
    return wrap;
  }

  function buildExtractCards(msg, extraction) {
    const extracted = extraction?.extracted || {};
    const stack = h('div', { class: 'card-stack' });
    let count = 0;

    const code = extracted.codes?.[0] || codeFor(msg.id);
    if (code) {
      stack.append(buildOtpCard(code));
      count += 1;
    }

    const txn = extracted.transaction;
    if (txn && txn.amount) {
      const card = h('div', { class: 'mini-card' });
      card.append(h('div', { class: 'mini-card-head' }, icon('i-wallet'), h('span', { text: 'Transaction' })));
      const amountRow = h('div', { class: 'txn-row' });
      amountRow.append(h('span', {
        class: `txn-amount${txn.direction === 'credit' ? ' credit' : ''}`,
        text: `${txn.direction === 'credit' ? '+' : '−'}${money(txn.amount, { currency: txn.currency || 'INR' })}`,
      }));
      if (txn.merchant) amountRow.append(h('span', { class: 'txn-merchant', text: txn.merchant }));
      card.append(amountRow);
      const metaRow = h('div', { class: 'txn-meta' });
      if (txn.account) metaRow.append(h('span', {}, h('b', { text: txn.account })));
      if (txn.balance) metaRow.append(h('span', {}, 'Balance ', h('b', { text: money(txn.balance, { currency: txn.currency || 'INR' }) })));
      if (txn.category) metaRow.append(h('span', { text: txn.category }));
      if (metaRow.childElementCount) card.append(metaRow);
      stack.append(card);
      count += 1;
    }

    const reminder = extracted.reminder;
    if (reminder && reminder.title) {
      const card = h('div', { class: 'mini-card' });
      card.append(h('div', { class: 'mini-card-head' }, icon('i-bell'), h('span', { text: `Reminder · ${reminder.kind || 'custom'}` })));
      card.append(h('div', { class: 'txn-row' }, h('span', { class: 'txn-merchant', text: reminder.title })));
      const metaRow = h('div', { class: 'txn-meta' });
      if (reminder.due_at) metaRow.append(h('span', { text: absoluteTime(reminder.due_at) }));
      if (reminder.amount) metaRow.append(h('span', {}, h('b', { text: money(reminder.amount) })));
      if (metaRow.childElementCount) card.append(metaRow);
      stack.append(card);
      count += 1;
    }

    const delivery = extracted.delivery;
    if (delivery && (delivery.status || delivery.tracking_id)) {
      const card = h('div', { class: 'mini-card' });
      card.append(h('div', { class: 'mini-card-head' }, icon('i-package'), h('span', { text: 'Delivery' })));
      const line = h('div', { class: 'txn-row' });
      line.append(h('span', { class: 'txn-merchant', text: `${delivery.courier || 'Courier'} · ${statusLabel(delivery.status)}` }));
      card.append(line);
      const metaRow = h('div', { class: 'txn-meta' });
      if (delivery.tracking_id) metaRow.append(h('span', { class: 'mono', text: delivery.tracking_id }));
      if (delivery.eta) metaRow.append(h('span', { text: `ETA ${absoluteTime(delivery.eta)}` }));
      if (metaRow.childElementCount) card.append(metaRow);
      stack.append(card);
      count += 1;
    }

    return count ? stack : null;
  }

  function buildOtpCard(code) {
    const card = h('div', { class: 'mini-card' });
    card.append(h('div', { class: 'mini-card-head' }, icon('i-code'), h('span', { text: 'One-time code' })));
    const value = h('button', {
      type: 'button',
      class: 'otp-value',
      title: 'Copy code',
      text: code.code,
      onclick: () => copyText(code.code, 'Code copied'),
    });
    const side = h('div', { class: 'otp-side' });
    const timer = h('span', { class: 'otp-timer' });
    side.append(h('span', { class: 'section-note', text: code.purpose ? code.purpose : 'verification' }), timer);
    card.append(h('div', { class: 'otp-digits' }, value, side));
    const bar = h('div', { class: 'otp-bar' });
    const fill = h('span');
    bar.append(fill);
    card.append(bar);

    const expires = Number(code.expires_at) || 0;
    const started = Date.now();
    const tick = () => {
      const now = Date.now();
      const left = expires - now;
      if (left <= 0) {
        timer.textContent = 'Expired';
        timer.classList.add('is-urgent');
        value.classList.add('is-expired');
        fill.style.width = '0%';
        bar.classList.add('is-urgent');
        return false;
      }
      timer.replaceChildren(icon('i-clock'), h('span', { class: 'num', text: `${countdown(expires, now)} left` }));
      timer.classList.toggle('is-urgent', left < 60000);
      bar.classList.toggle('is-urgent', left < 60000);
      const total = Math.max(1, expires - started);
      fill.style.width = `${Math.max(0, Math.min(100, (left / total) * 100))}%`;
      return true;
    };
    tick();
    if (expires > Date.now()) {
      const interval = setInterval(() => {
        if (!tick() || !card.isConnected) clearInterval(interval);
      }, 1000);
      liveTimers.add(interval);
      addCleanup(() => clearInterval(interval));
    }
    return card;
  }

  function statusLabel(status) {
    return {
      ordered: 'Order placed',
      out_for_delivery: 'Out for delivery',
      delivered: 'Delivered',
      in_transit: 'In transit',
      shipped: 'Shipped',
      picked_up: 'Picked up',
      delayed: 'Delayed',
      returned: 'Returned',
      failed: 'Delivery failed',
    }[status] || (status ? String(status).replace(/_/g, ' ') : 'Awaiting update');
  }

  /* ---------------- why popover ---------------- */

  async function openWhy(anchor, msg) {
    const body = h('div', { class: 'pop-body' });
    body.append(h('div', { class: 'hint', text: 'Re-running the classifier on this exact text…' }));
    const pop = popover({ title: 'Why this category?', content: body, anchor });
    try {
      const result = await post('/classify', { sender: msg.sender, body: msg.body, apply_user_rules: true });
      if (!pop.isConnected) return;
      body.replaceChildren();
      const verdict = h('div', { class: 'tester-verdict' });
      verdict.append(catChip(result.category), h('span', { class: 'section-note num', text: `${Math.round((result.confidence || 0) * 100)}% confidence` }));
      body.append(verdict);

      const scores = Object.entries(result.scores || {}).sort((a, b) => b[1] - a[1]).slice(0, 5);
      if (scores.length) {
        const max = Math.max(...scores.map(([, v]) => Number(v) || 0), 0.001);
        const list = h('div', { class: 'score-list' });
        for (const [cat, score] of scores) {
          const line = h('div', { class: `score-line cat-${cat}` });
          line.append(h('span', { class: 'score-name', text: cat }));
          const track = h('div', { class: 'score-track' });
          track.append(h('span', { class: 'score-fill', style: { width: `${Math.max(2, (Number(score) / max) * 100)}%` } }));
          line.append(track, h('span', { class: 'score-val num', text: Number(score).toFixed(1) }));
          list.append(line);
        }
        body.append(list);
      }

      const evidence = Array.isArray(result.evidence) ? result.evidence : [];
      if (evidence.length) {
        const list = h('div', { class: 'evidence-list' });
        for (const item of evidence.slice(0, 8)) {
          const row = h('div', { class: `evidence cat-${item.category}` });
          row.append(h('span', { class: 'evidence-kind', text: item.kind || 'rule' }));
          const middle = h('div', { class: 'evidence-body' });
          middle.append(h('code', { text: item.pattern || '' }));
          if (item.match) middle.append(h('span', { class: 'section-note', text: `matched “${item.match}”` }));
          row.append(middle);
          row.append(h('span', { class: 'evidence-weight num', text: `${item.weight > 0 ? '+' : ''}${Number(item.weight).toFixed(1)}` }));
          list.append(row);
        }
        body.append(list);
      }
      if (result.reason) {
        body.append(h('div', { class: 'reason' }, icon('i-info'), h('span', { text: result.reason })));
      }
      if (!evidence.length && !scores.length) {
        body.append(h('p', { class: 'hint', text: 'No rule matched, so it defaulted to personal with low confidence.' }));
      }
    } catch (err) {
      if (!pop.isConnected) return;
      body.replaceChildren(h('p', { class: 'hint', text: err.message || 'Could not re-run the classifier.' }));
    }
  }

  /* ---------------- category menu / block / delete ---------------- */

  function openCategoryMenu(anchor, thread) {
    const list = h('div', { class: 'pop-body' });
    list.append(h('p', { class: 'hint', text: 'Moving a conversation teaches the ruleset a sender rule, so future messages from it land in the same place.' }));
    for (const [id, label] of Object.entries(CATEGORY_LABEL)) {
      const btn = h('button', {
        type: 'button',
        class: 'nav-item',
        style: { width: '100%' },
        onclick: async () => {
          popEl.remove();
          try {
            const res = await patch(`/threads/${thread.id}`, { category: id });
            toast(res?.rule_created ? `Moved to ${label}, and a sender rule was added.` : `Moved to ${label}.`, 'ok');
            window.__smsgridRefresh?.({ quiet: true });
            paintConversation(thread.id);
          } catch (err) {
            toastError(err, 'Could not move this conversation.');
          }
        },
      }, catChip(id), h('span', { class: 'nav-label', text: label }));
      if (thread.category === id) btn.setAttribute('aria-current', 'true');
      list.append(btn);
    }
    const popEl = popover({ title: 'Move to category', content: list, anchor });
  }

  async function blockSender(address) {
    if (!address) return;
    const { confirmDialog } = await import('../ui.js');
    const ok = await confirmDialog({
      title: 'Block this sender?',
      text: `${address} will be added to your blocklist. Its messages are marked as spam and future ones are blocked at intake.`,
      confirmLabel: 'Block sender',
      danger: true,
    });
    if (!ok) return;
    try {
      await post('/blocklist', { address });
      toast(`${address} blocked.`, 'ok');
      if (state.route.name === 'conversation') ctx.navigate('/');
      else load({ keepSelection: true });
      window.__smsgridRefresh?.({ quiet: true });
    } catch (err) {
      toastError(err, 'Could not block that sender.');
    }
  }

  async function deleteMessage(msg, thread) {
    try {
      await del(`/messages/${msg.id}`);
      toast('Message deleted.', 'ok');
      window.__smsgridRefresh?.({ quiet: true });
      if (state.route.name === 'conversation') ctx.navigate('/');
      else load({ keepSelection: true });
    } catch (err) {
      toastError(err, 'Could not delete that message.');
    }
  }

  /* ---------------- keyboard ---------------- */

  function keyboard(event) {
    const key = event.key;
    const focused = inbox.focusedId;
    if (key === 'j' || key === 'k' || key === 'ArrowDown' || key === 'ArrowUp') {
      if (!items.length) return;
      event.preventDefault();
      const current = items.findIndex((m) => m.id === focused);
      const delta = key === 'j' || key === 'ArrowDown' ? 1 : -1;
      const next = Math.min(items.length - 1, Math.max(0, (current === -1 ? 0 : current) + delta));
      inbox.selected = next;
      markActive(items[next].id);
      return;
    }
    if (key === 'Enter') {
      const msg = items.find((m) => m.id === focused);
      if (msg) {
        event.preventDefault();
        openThread(msg, inbox.selected);
      }
      return;
    }
    if (key === 'e' && focused) {
      const msg = items.find((m) => m.id === focused);
      if (!msg) return;
      event.preventDefault();
      patch(`/threads/${msg.thread_id || msg.id}`, { archived: true })
        .then(() => {
          toast('Archived.', 'ok');
          window.__smsgridRefresh?.({ quiet: true });
          load({ keepSelection: true });
        })
        .catch((err) => toastError(err, 'Could not archive.'));
      return;
    }
    if (key === 's' && focused) {
      const msg = items.find((m) => m.id === focused);
      if (!msg) return;
      event.preventDefault();
      toggleStar(msg, rowIndex.get(msg.id)?.querySelector('.row-star') || h('span'), rowIndex.get(msg.id));
      return;
    }
    if (key === 'r' && focused) {
      const msg = items.find((m) => m.id === focused);
      if (!msg) return;
      event.preventDefault();
      patch(`/messages/${msg.id}`, { read: !msg.read }).then(() => load({ keepSelection: true }));
    }
  }

  window.__smsgridKeys = keyboard;
  addCleanup(() => {
    if (window.__smsgridKeys === keyboard) window.__smsgridKeys = null;
    for (const timer of liveTimers) clearInterval(timer);
    liveTimers.clear();
  });

  /* ---------------- first paint ---------------- */

  await hydrateExtras();

  if (isConversation) {
    paintEmptyReadPane();
    await Promise.all([
      load(),
      paintConversation(route.params.id, { focusMessageId: null }),
    ]);
  } else {
    paintEmptyReadPane();
    const selected = items.find((m) => m.id === inbox.focusedId) || null;
    if (selected && window.innerWidth >= 1024) {
      /* nothing open by default: the list is the destination */
    }
    await load();
    if (window.innerWidth < 768) split.classList.remove('has-open');
  }

  return () => {
    for (const fn of cleanupFns) {
      try {
        fn();
      } catch {
        /* cleanup must never throw */
      }
    }
    cleanupFns = [];
  };

  /* ---------------- data helpers ---------------- */

  async function hydrateExtras() {
    state.codesByMessage = state.codesByMessage || new Map();
    state.classified = state.classified || new Map();
    try {
      const codes = await get('/codes?active=true');
      for (const code of codes?.items || []) {
        if (code && code.message_id) state.codesByMessage.set(code.message_id, code);
      }
    } catch {
      /* codes are an enhancement in the list; the page reports its own errors */
    }
  }
}
