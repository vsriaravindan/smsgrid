/* views/reminders.js — Today / This week / Later, snooze + done. */

import { get, patch } from '../api.js';
import { state } from '../state.js';
import {
  h, icon, clear, money, absoluteTime, dueLabel, toast, toastError, emptyState,
  skeletonCard, plural,
} from '../ui.js';

const DAY = 86400000;

const KIND_META = {
  bill: { icon: 'i-wallet', label: 'Bill', ink: 'var(--order)', bg: 'var(--order-bg)' },
  travel: { icon: 'i-package', label: 'Travel', ink: 'var(--personal)', bg: 'var(--personal-bg)' },
  delivery: { icon: 'i-package', label: 'Delivery', ink: 'var(--transaction)', bg: 'var(--transaction-bg)' },
  appointment: { icon: 'i-clock', label: 'Appointment', ink: 'var(--promotion)', bg: 'var(--promotion-bg)' },
  custom: { icon: 'i-bell', label: 'Reminder', ink: 'var(--accent)', bg: 'var(--accent-soft)' },
};

export default async function renderReminders(root) {
  const page = h('div', { class: 'page module-page' });
  root.append(page);

  const head = h('div', { class: 'page-head' });
  const titles = h('div', {});
  titles.append(h('h1', { class: 'page-title', text: 'Reminders' }));
  titles.append(h('p', { class: 'page-sub', text: 'Bills, travel and appointments pulled out of message text. Snooze moves the date; done removes it from the queue.' }));
  head.append(titles);
  const actions = h('div', { class: 'page-actions' });
  actions.append(h('button', { type: 'button', class: 'btn', text: 'Refresh', onclick: () => load({ quiet: false }) }));
  head.append(actions);
  page.append(head);

  const body = h('div', {});
  page.append(body);
  let showDone = false;
  const toggleWrap = h('div', { class: 'table-tools' });
  page.insertBefore(toggleWrap, body);
  const toggleBtn = h('button', {
    type: 'button', class: 'chip', 'aria-pressed': 'false', text: 'Show completed',
    onclick: () => {
      showDone = !showDone;
      toggleBtn.classList.toggle('is-active', showDone);
      toggleBtn.setAttribute('aria-pressed', String(showDone));
      load({ quiet: true });
    },
  });
  toggleWrap.append(toggleBtn);

  let items = [];

  async function load({ quiet = false } = {}) {
    if (!quiet) body.replaceChildren(skeletonCard(96), skeletonCard(96), skeletonCard(96));
    try {
      const data = await get(showDone ? '/reminders' : '/reminders?status=pending');
      items = Array.isArray(data?.items) ? data.items.slice() : [];
      if (!showDone) items = items.filter((r) => r.status !== 'done');
      paint();
      state.counts = { ...state.counts, reminders: items.filter((r) => r.status !== 'done').length };
    } catch (err) {
      clear(body);
      body.append(emptyState({
        iconName: 'i-alert',
        title: 'Could not load reminders',
        text: err.message || 'The service did not answer.',
        actions: [{ label: 'Try again', primary: true, onClick: () => load() }],
      }));
      toastError(err, 'Could not load reminders.');
    }
  }

  function bucketOf(reminder, now) {
    const due = Number(reminder.due_at) || 0;
    if (!due) return 'later';
    const endOfToday = new Date();
    endOfToday.setHours(23, 59, 59, 999);
    if (due <= endOfToday.getTime()) return 'today';
    if (due <= endOfToday.getTime() + 7 * DAY) return 'week';
    return 'later';
  }

  function paint() {
    clear(body);
    if (!items.length) {
      body.append(emptyState({
        iconName: 'i-bell',
        title: showDone ? 'Nothing here' : 'No reminders yet',
        text: showDone
          ? 'Nothing matches. Untick “Show completed” to see what is still pending.'
          : 'When an SMS says “pay by 15 Dec”, carries a PNR, or promises a delivery window, it becomes a reminder here — with the amount and the date.',
        actions: [{ label: 'Open inbox', href: '#/' }],
        className: 'is-page',
      }));
      return;
    }
    const now = Date.now();
    const groups = { today: [], week: [], later: [], done: [] };
    for (const reminder of items) {
      if (reminder.status === 'done') groups.done.push(reminder);
      else groups[bucketOf(reminder, now)].push(reminder);
    }
    const sortByDue = (a, b) => (Number(a.due_at) || 0) - (Number(b.due_at) || 0);
    groups.today.sort(sortByDue);
    groups.week.sort(sortByDue);
    groups.later.sort(sortByDue);
    groups.done.sort((a, b) => (Number(b.due_at) || 0) - (Number(a.due_at) || 0));

    const plan = [
      ['today', 'Today', 'Anything due before midnight'],
      ['week', 'This week', 'The next seven days'],
      ['later', 'Later', 'Beyond a week, or no date found'],
    ];
    if (showDone) plan.push(['done', 'Completed', '']);
    for (const [key, title, note] of plan) {
      const list = groups[key];
      if (!list.length && key === 'done') continue;
      const group = h('section', { class: 'rem-group' });
      const headEl = h('div', { class: 'rem-group-head' });
      headEl.append(h('h2', { class: 'rem-group-title', text: title }));
      headEl.append(h('span', { class: 'rem-count num', text: String(list.length) }));
      if (note && list.length) headEl.append(h('span', { class: 'section-note', text: note }));
      group.append(headEl);
      if (!list.length) {
        group.append(h('div', { class: 'card', style: { padding: '14px 16px' } }, h('p', { class: 'hint', text: 'Nothing due here. ' })));
        if (key === 'today') group.querySelector('.hint').textContent = 'Nothing due today. Enjoy the quiet.';
      } else {
        const grid = h('div', { class: 'rem-list' });
        for (const reminder of list) grid.append(buildCard(reminder));
        group.append(grid);
      }
      body.append(group);
    }
  }

  function buildCard(reminder) {
    const meta = KIND_META[reminder.kind] || KIND_META.custom;
    const card = h('article', {
      class: `card rem-card${reminder.status === 'done' ? ' is-done' : ''}`,
      style: { '--c-ink': meta.ink, '--c-bg': meta.bg },
      'aria-label': `${meta.label} reminder: ${reminder.title}`,
    });
    const iconBox = h('div', { class: 'rem-icon' }, icon(meta.icon));
    card.append(iconBox);

    const main = h('div', { class: 'rem-main' });
    main.append(h('h3', { class: 'rem-title', text: reminder.title || `${meta.label} reminder` }));

    const metaRow = h('div', { class: 'rem-meta' });
    if (reminder.amount !== null && reminder.amount !== undefined) {
      metaRow.append(h('span', { class: 'rem-amount', text: money(reminder.amount) }));
    }
    const due = h('span', { class: `rem-due${isOverdue(reminder) ? ' is-overdue' : ''}` });
    due.append(icon('i-clock'), h('span', { text: reminder.due_at ? `${absoluteTime(reminder.due_at)} · ${dueLabel(reminder.due_at)}` : 'No due date' }));
    metaRow.append(due);
    if (reminder.sender) metaRow.append(h('span', { class: 'mono section-note', text: reminder.sender }));
    if (reminder.status === 'done') metaRow.append(h('span', { class: 'pill pill-muted', text: 'Done' }));
    main.append(metaRow);

    const actions = h('div', { class: 'rem-actions' });
    if (reminder.status !== 'done') {
      actions.append(h('button', {
        type: 'button', class: 'btn btn-sm btn-primary',
        onclick: () => act(reminder, { status: 'done' }, 'Marked done.'),
      }, icon('i-check', 'icon-sm'), h('span', { text: 'Done' })));
      actions.append(h('button', {
        type: 'button', class: 'btn btn-sm',
        onclick: () => act(reminder, { snooze_minutes: 60 }, 'Snoozed an hour.'),
      }, h('span', { text: 'Snooze 1h' })));
      actions.append(h('button', {
        type: 'button', class: 'btn btn-sm',
        onclick: () => act(reminder, { snooze_minutes: 1440 }, 'Snoozed a day.'),
      }, h('span', { text: '1d' })));
    } else {
      actions.append(h('button', {
        type: 'button', class: 'btn btn-sm',
        onclick: () => act(reminder, { status: 'pending' }, 'Marked pending again.'),
      }, h('span', { text: 'Reopen' })));
    }
    if (reminder.message_id) {
      actions.append(h('a', { class: 'btn btn-sm btn-ghost', href: `#/c/${reminder.message_id}` }, h('span', { text: 'Open SMS' })));
    }
    main.append(actions);
    card.append(main);
    return card;
  }

  function isOverdue(reminder) {
    if (reminder.status === 'done' || !reminder.due_at) return false;
    return Number(reminder.due_at) < Date.now();
  }

  async function act(reminder, body, message) {
    try {
      await patch(`/reminders/${reminder.id}`, body);
      toast(message, 'ok', { ttl: 1900 });
      await load({ quiet: true });
      window.__smsgridRefresh?.({ quiet: true });
    } catch (err) {
      toastError(err, 'Could not update that reminder.');
    }
  }

  await load();
}
