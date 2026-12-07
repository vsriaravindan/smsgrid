/* views/orders.js — delivery tracking cards with a status stepper. */

import { get } from '../api.js';
import { state } from '../state.js';
import {
  h, icon, clear, absoluteTime, relativeTime, toastError, emptyState, skeletonCard, plural,
} from '../ui.js';

const STEPS = [
  { id: 'ordered', label: 'Ordered' },
  { id: 'shipped', label: 'Shipped' },
  { id: 'in_transit', label: 'In transit' },
  { id: 'out_for_delivery', label: 'Out for delivery' },
  { id: 'delivered', label: 'Delivered' },
];

const STATUS_INDEX = {
  ordered: 0,
  placed: 0,
  confirmed: 0,
  shipped: 1,
  picked_up: 1,
  in_transit: 2,
  delayed: 2,
  out_for_delivery: 3,
  delivered: 4,
  returned: 2,
  failed: 2,
};

export default async function renderOrders(root) {
  const page = h('div', { class: 'page module-page' });
  root.append(page);

  const head = h('div', { class: 'page-head' });
  const titles = h('div', {});
  titles.append(h('h1', { class: 'page-title', text: 'Tracking' }));
  titles.append(h('p', { class: 'page-sub', text: 'Courier messages become parcels. The stepper shows where each one is, using the words the courier actually sent.' }));
  head.append(titles);
  const actions = h('div', { class: 'page-actions' });
  actions.append(h('button', { type: 'button', class: 'btn', text: 'Refresh', onclick: () => load({ quiet: false }) }));
  head.append(actions);
  page.append(head);

  const filterBar = h('div', { class: 'table-tools' });
  page.append(filterBar);
  let onlyActive = true;
  const activeChip = h('button', {
    type: 'button', class: 'chip is-active', 'aria-pressed': 'true', text: 'In progress',
    onclick: () => {
      onlyActive = !onlyActive;
      activeChip.classList.toggle('is-active', onlyActive);
      activeChip.setAttribute('aria-pressed', String(onlyActive));
      paint();
    },
  });
  filterBar.append(activeChip);

  const body = h('div', {});
  page.append(body);
  let items = [];

  async function load({ quiet = false } = {}) {
    if (!quiet) body.replaceChildren(skeletonCard(160), skeletonCard(160));
    try {
      const data = await get('/orders');
      items = Array.isArray(data?.items) ? data.items.slice() : [];
      paint();
      state.counts = { ...state.counts, orders: items.filter((o) => o.status !== 'delivered').length };
    } catch (err) {
      clear(body);
      body.append(emptyState({
        iconName: 'i-alert',
        title: 'Could not load deliveries',
        text: err.message || 'The service did not answer.',
        actions: [{ label: 'Try again', primary: true, onClick: () => load() }],
      }));
      toastError(err, 'Could not load deliveries.');
    }
  }

  function paint() {
    clear(body);
    let list = onlyActive ? items.filter((o) => o.status !== 'delivered') : items;
    list = list.slice().sort((a, b) => {
      const aDone = a.status === 'delivered' ? 1 : 0;
      const bDone = b.status === 'delivered' ? 1 : 0;
      if (aDone !== bDone) return aDone - bDone;
      return (Number(a.eta) || Number.MAX_SAFE_INTEGER) - (Number(b.eta) || Number.MAX_SAFE_INTEGER);
    });
    if (!list.length) {
      body.append(emptyState({
        iconName: 'i-package',
        title: onlyActive && items.length ? 'Nothing in transit' : 'No parcels tracked',
        text: onlyActive && items.length
          ? 'Every parcel found in your messages has been delivered. Untick “In progress” to see the history.'
          : 'Courier texts from Blue Dart, Delhivery, DTDC, Ekart and Amazon become tracking cards here, with the tracking number and ETA.',
        className: 'is-page',
        actions: [{ label: 'Open inbox', href: '#/' }],
      }));
      return;
    }
    const grid = h('div', { class: 'grid', style: { gridTemplateColumns: 'repeat(auto-fill, minmax(340px, 1fr))' } });
    for (const order of list) grid.append(buildCard(order));
    body.append(grid);
    if (items.length) body.append(h('p', { class: 'section-note', style: { marginTop: '10px' }, text: `${plural(items.length, 'parcel')} found in your messages.` }));
  }

  function buildCard(order) {
    const card = h('article', { class: 'card order-card', 'aria-label': `Parcel from ${order.merchant || order.courier || 'a courier'}` });
    const headEl = h('div', { class: 'order-head' });
    const art = h('div', { class: 'rem-icon', style: { '--c-ink': 'var(--order)', '--c-bg': 'var(--order-bg)' } }, icon('i-package'));
    headEl.append(art);
    const main = h('div', { class: 'order-main' });
    main.append(h('h2', { class: 'order-title', text: order.merchant || order.courier || 'Parcel' }));
    const sub = h('div', { class: 'order-sub' });
    if (order.courier) sub.append(h('span', { text: order.courier }));
    if (order.tracking_id) sub.append(h('span', { class: 'tracking-id', text: order.tracking_id }));
    if (order.eta) sub.append(h('span', { title: absoluteTime(order.eta), text: `ETA ${relativeTime(order.eta)}` }));
    main.append(sub);
    headEl.append(main);
    if (order.status) {
      headEl.append(h('span', { class: `pill ${order.status === 'delivered' ? 'pill-amount is-debit' : 'pill-warn'}`, text: statusLabel(order.status) }));
    }
    card.append(headEl);

    card.append(buildStepper(order.status));

    if (order.snippet) {
      card.append(h('p', { class: 'section-note', style: { fontStyle: 'normal' }, text: order.snippet }));
    }
    if (order.message_id) {
      card.append(h('div', {}, h('a', { class: 'btn btn-sm btn-ghost', href: `#/c/${order.message_id}` }, h('span', { text: 'Open the SMS' }))));
    }
    return card;
  }

  function buildStepper(status) {
    const current = STATUS_INDEX[status] ?? 0;
    const delivered = status === 'delivered';
    const stepper = h('div', { class: 'stepper', role: 'list', 'aria-label': 'Delivery progress' });
    STEPS.forEach((step, index) => {
      const done = index < current || (index === current && delivered);
      const now = index === current && !delivered;
      const el = h('div', { class: `step${done ? ' is-done' : ''}${now ? ' is-now' : ''}`, role: 'listitem' });
      el.append(h('span', { class: 'step-line', 'aria-hidden': 'true' }));
      const dot = h('span', { class: 'step-dot' }, icon('i-check'));
      el.append(dot);
      el.append(h('span', { class: 'step-label', text: step.label }));
      if (now) el.setAttribute('aria-current', 'step');
      stepper.append(el);
    });
    return stepper;
  }

  function statusLabel(status) {
    return {
      ordered: 'Order placed',
      placed: 'Order placed',
      confirmed: 'Confirmed',
      shipped: 'Shipped',
      picked_up: 'Picked up',
      in_transit: 'In transit',
      out_for_delivery: 'Out for delivery',
      delivered: 'Delivered',
      delayed: 'Delayed',
      returned: 'Returned',
      failed: 'Failed',
    }[status] || String(status || '').replace(/_/g, ' ');
  }

  await load();
}
