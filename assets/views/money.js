/* views/money.js — KPIs, 14-day inline SVG chart, category bars, merchants, table. */

import { get, qs } from '../api.js';
import {
  h, s, icon, clear, money, absoluteDate, toastError, emptyState, skeletonCard,
  plural, catChip,
} from '../ui.js';

const DAY = 86400000;

const TXN_CATEGORY_ICON = {
  food: 'i-tag',
  shopping: 'i-package',
  travel: 'i-package',
  utilities: 'i-wallet',
  entertainment: 'i-tag',
  income: 'i-wallet',
  transfer: 'i-wallet',
  other: 'i-wallet',
};

export default async function renderMoney(root) {
  const page = h('div', { class: 'page module-page' });
  root.append(page);

  const head = h('div', { class: 'page-head' });
  const titles = h('div', {});
  titles.append(h('h1', { class: 'page-title', text: 'Money' }));
  titles.append(h('p', { class: 'page-sub', text: 'A passbook built from bank and UPI texts. Debits, credits and balances are read from the message text — no bank connection.' }));
  head.append(titles);
  const actions = h('div', { class: 'page-actions' });
  actions.append(h('a', { class: 'btn', href: '/api/export/csv', download: 'smsgrid-transactions.csv' }, icon('i-download', 'icon-sm'), h('span', { text: 'Export CSV' })));
  actions.append(h('button', { type: 'button', class: 'btn', text: 'Refresh', onclick: () => load({ quiet: false }) }));
  head.append(actions);
  page.append(head);

  const filterBar = h('div', { class: 'table-tools' });
  page.append(filterBar);

  const body = h('div', {});
  page.append(body);

  const filter = { range: '30', account: '' };

  const rangeChips = h('div', { class: 'chips', style: { marginTop: '0' } });
  const ranges = [
    { id: '7', label: '7 days' },
    { id: '30', label: '30 days' },
    { id: '90', label: '90 days' },
    { id: 'all', label: 'All time' },
  ];
  const rangeNodes = new Map();
  for (const range of ranges) {
    const chip = h('button', {
      type: 'button', class: `chip${range.id === filter.range ? ' is-active' : ''}`, text: range.label,
      'aria-pressed': String(range.id === filter.range),
      onclick: () => {
        filter.range = range.id;
        for (const [id, node] of rangeNodes) {
          node.classList.toggle('is-active', id === range.id);
          node.setAttribute('aria-pressed', String(id === range.id));
        }
        load();
      },
    });
    rangeNodes.set(range.id, chip);
    rangeChips.append(chip);
  }
  filterBar.append(rangeChips);

  const accountSelect = h('select', {
    class: 'select', 'aria-label': 'Filter by account', style: { width: 'auto', minWidth: '150px', height: '30px' },
    onchange: () => {
      filter.account = accountSelect.value;
      load();
    },
  });
  accountSelect.append(h('option', { value: '', text: 'All accounts' }));
  filterBar.append(accountSelect);

  let loadedAccounts = new Set();

  function rangeQuery() {
    if (filter.range === 'all') return {};
    const days = Number(filter.range) || 30;
    const to = Date.now();
    const from = to - days * DAY;
    return { from, to };
  }

  async function load({ quiet = false } = {}) {
    if (!quiet) {
      body.replaceChildren(
        h('div', { class: 'grid grid-kpi' }, skeletonCard(86), skeletonCard(86), skeletonCard(86), skeletonCard(86)),
        h('div', { class: 'section' }, skeletonCard(220)),
      );
    }
    try {
      const params = { ...rangeQuery(), limit: 500 };
      if (filter.account) params.account = filter.account;
      const data = await get(`/ledger${qs(params)}`);
      paint(data || {});
    } catch (err) {
      clear(body);
      body.append(emptyState({
        iconName: 'i-alert',
        title: 'Could not load the ledger',
        text: err.message || 'The service did not answer.',
        actions: [{ label: 'Try again', primary: true, onClick: () => load() }],
      }));
      toastError(err, 'Could not load the ledger.');
    }
  }

  function paint(data) {
    const summary = data.summary || {};
    const transactions = Array.isArray(data.transactions) ? data.transactions : [];
    const byMerchant = Array.isArray(data.by_merchant) ? data.by_merchant : [];
    const byCategory = Array.isArray(data.by_category) ? data.by_category : [];
    clear(body);

    /* accounts in the filter */
    const accounts = new Set(transactions.map((t) => t.account).filter(Boolean));
    if (accounts.size !== loadedAccounts.size || [...accounts].some((a) => !loadedAccounts.has(a))) {
      loadedAccounts = accounts;
      const previous = accountSelect.value;
      accountSelect.replaceChildren(h('option', { value: '', text: 'All accounts' }));
      for (const account of [...accounts].sort()) {
        accountSelect.append(h('option', { value: account, text: account }));
      }
      if (previous && accounts.has(previous)) accountSelect.value = previous;
    }

    /* KPIs */
    const kpis = h('div', { class: 'grid grid-kpi' });
    kpis.append(
      kpi('Spent', money(summary.debit || 0), `${plural(summary.count || 0, 'transaction')} in range`, 'i-wallet'),
      kpi('Received', money(summary.credit || 0), 'credits to your accounts', 'i-download', { credit: true }),
      kpi('Net', money(summary.net || 0, { sign: Number(summary.net || 0) >= 0 ? '+' : '' }), Number(summary.net || 0) >= 0 ? 'more in than out' : 'more out than in', 'i-wallet'),
      kpi('Average', money(summary.count ? Math.round(((Number(summary.debit) || 0) / Number(summary.count)) * 100) / 100 : 0), 'per transaction', 'i-sliders'),
    );
    body.append(kpis);

    if (!transactions.length && !summary.count) {
      body.append(emptyState({
        iconName: 'i-wallet',
        title: 'No transactions in this range',
        text: 'Bank and UPI alerts are read automatically once they arrive. Try a wider date range, or load the demo inbox to see a passbook.',
        actions: [{ label: 'Wider range', onClick: () => { filter.range = 'all'; rangeNodes.forEach((n, id) => { n.classList.toggle('is-active', id === 'all'); }); load(); } }, { label: 'Open inbox', href: '#/' }],
      }));
      return;
    }

    /* chart + categories */
    const grid = h('div', { class: 'money-grid section' });
    grid.append(buildChart(transactions));
    grid.append(buildCategories(byCategory, summary));
    body.append(grid);

    /* merchants */
    if (byMerchant.length) {
      const section = h('div', { class: 'section' });
      const headEl = h('div', { class: 'section-head' });
      headEl.append(h('h2', { class: 'section-title', text: 'Top merchants' }));
      headEl.append(h('span', { class: 'section-note', text: 'by spend, in this range' }));
      section.append(headEl);
      const list = h('div', { class: 'card merchant-list' });
      byMerchant.slice(0, 8).forEach((merchant, index) => {
        const row = h('div', { class: 'merchant-row' });
        row.append(h('span', { class: 'merchant-rank num', text: String(index + 1) }));
        row.append(h('span', { class: 'merchant-name', text: merchant.name || 'Unknown' }));
        const amount = h('span', { class: 'merchant-amt num' });
        amount.append(h('span', { text: money(merchant.amount || 0) }));
        if (merchant.count) amount.append(h('span', { class: 'merchant-count', text: `${merchant.count}×` }));
        row.append(amount);
        list.append(row);
      });
      section.append(list);
      body.append(section);
    }

    /* table */
    const section = h('div', { class: 'section' });
    const headEl = h('div', { class: 'section-head' });
    headEl.append(h('h2', { class: 'section-title', text: 'Transactions' }));
    headEl.append(h('span', { class: 'section-note num', text: `${transactions.length} shown` }));
    section.append(headEl);
    section.append(buildTable(transactions));
    body.append(section);
  }

  function kpi(label, value, foot, iconName, opts = {}) {
    const card = h('div', { class: 'card kpi' });
    card.append(h('div', { class: 'kpi-label' }, icon(iconName, 'icon-sm'), h('span', { text: label })));
    card.append(h('div', { class: `kpi-value${opts.credit ? ' is-credit' : ''}`, text: value }));
    if (foot) card.append(h('div', { class: 'kpi-foot', text: foot }));
    return card;
  }

  function buildChart(transactions) {
    const days = 14;
    const buckets = new Map();
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    for (let i = days - 1; i >= 0; i -= 1) {
      const key = new Date(today.getTime() - i * DAY).toDateString();
      buckets.set(key, { day: new Date(today.getTime() - i * DAY), spend: 0, count: 0 });
    }
    for (const txn of transactions) {
      const at = Number(txn.occurred_at) || 0;
      if (!at) continue;
      const key = new Date(at).toDateString();
      const bucket = buckets.get(key);
      if (!bucket) continue;
      if (txn.direction === 'debit') bucket.spend += Math.abs(Number(txn.amount) || 0);
      bucket.count += 1;
    }
    const values = [...buckets.values()];
    const max = Math.max(...values.map((v) => v.spend), 1);

    const card = h('div', { class: 'card chart-card' });
    const headEl = h('div', { class: 'chart-head' });
    headEl.append(h('h3', { text: 'Spend, last 14 days' }));
    const total = values.reduce((sum, v) => sum + v.spend, 0);
    headEl.append(h('span', { class: 'section-note num', text: `${money(total)} total` }));
    card.append(headEl);

    const W = 620;
    const H = 176;
    const padL = 4;
    const padR = 4;
    const padT = 10;
    const padB = 26;
    const innerW = W - padL - padR;
    const innerH = H - padT - padB;
    const slot = innerW / days;
    const barW = Math.max(6, Math.min(26, slot * 0.52));

    const svg = s('svg', {
      class: 'chart-svg', viewBox: `0 0 ${W} ${H}`, role: 'img',
      'aria-label': `Daily spend for the last 14 days, totalling ${money(total)}`,
      preserveAspectRatio: 'none',
      style: { height: `${H}px` },
    });

    for (let i = 0; i <= 3; i += 1) {
      const y = padT + (innerH / 3) * i;
      svg.append(s('line', { class: 'chart-grid-line', x1: padL, x2: W - padR, y1: y, y2: y }));
    }

    values.forEach((bucket, index) => {
      const x = padL + slot * index + (slot - barW) / 2;
      const ratio = bucket.spend / max;
      const height = bucket.spend > 0 ? Math.max(3, ratio * innerH) : 2;
      const y = padT + innerH - height;
      const bar = s('rect', {
        class: `chart-bar${bucket.spend > 0 ? '' : ' is-empty'}`,
        x, y, width: barW, height, rx: Math.min(4, barW / 2),
      });
      const title = s('title');
      title.textContent = `${bucket.day.toLocaleDateString('en-IN', { day: 'numeric', month: 'short' })}: ${money(bucket.spend)} across ${plural(bucket.count, 'transaction')}`;
      bar.append(title);
      svg.append(bar);
      const showLabel = index === 0 || index === days - 1 || index === Math.floor(days / 2) || index === days - 4;
      if (showLabel) {
        const label = s('text', {
          class: 'chart-axis', x: padL + slot * index + slot / 2, y: H - 8, 'text-anchor': 'middle',
        });
        label.textContent = bucket.day.toLocaleDateString('en-IN', { day: 'numeric', month: 'short' });
        svg.append(label);
      }
    });

    card.append(svg);
    card.append(h('div', { class: 'legend' },
      h('span', {}, h('span', { class: 'swatch', style: { '--c-ink': 'var(--accent)' } }), 'debits'),
      h('span', {}, h('span', { class: 'swatch', style: { '--c-ink': 'var(--border-strong)' } }), 'no activity'),
    ));
    return card;
  }

  function buildCategories(byCategory, summary) {
    const card = h('div', { class: 'card' });
    const headEl = h('div', { class: 'set-head' });
    headEl.append(icon('i-sliders'), h('h3', { text: 'Where it went' }));
    card.append(headEl);
    const list = h('div', { class: 'cat-bars' });
    const entries = byCategory.length
      ? byCategory.map((c) => ({ name: c.name || c.category || 'other', amount: Number(c.amount) || 0, count: c.count }))
      : [];
    if (!entries.length) {
      card.append(h('div', { class: 'cat-bars' }, h('p', { class: 'hint', text: 'No category rollup for this range yet.' })));
      return card;
    }
    const max = Math.max(...entries.map((e) => e.amount), 1);
    for (const entry of entries.slice(0, 7)) {
      const line = h('div', { class: `cat-bar-line cat-${entry.name}` });
      line.append(h('span', { class: 'cat-bar-name', text: entry.name }));
      const track = h('div', { class: 'cat-bar-track' });
      track.append(h('span', { class: 'cat-bar-fill', style: { width: `${Math.max(2, (entry.amount / max) * 100)}%` } }));
      line.append(track, h('span', { class: 'cat-bar-val', text: money(entry.amount) }));
      list.append(line);
    }
    card.append(list);
    return card;
  }

  function buildTable(transactions) {
    const wrap = h('div', { class: 'table-wrap' });
    const table = h('table', { class: 'table' });
    const thead = h('thead');
    const headRow = h('tr');
    for (const [label, cls] of [['Date', ''], ['Merchant', ''], ['Category', ''], ['Account', ''], ['Balance', 't-right'], ['Amount', 't-right']]) {
      headRow.append(h('th', { class: cls, text: label, scope: 'col' }));
    }
    thead.append(headRow);
    const tbody = h('tbody');
    for (const txn of transactions.slice(0, 120)) {
      const row = h('tr', { dataset: { id: String(txn.id || '') } });
      row.append(h('td', { class: 't-muted', title: new Date(Number(txn.occurred_at) || 0).toISOString(), text: absoluteDate(txn.occurred_at) }));
      const merchantCell = h('td');
      merchantCell.append(h('span', { text: txn.merchant || (txn.direction === 'credit' ? 'Credit' : 'Debit') }));
      if (txn.message_id) {
        merchantCell.append(h('a', {
          href: `#/c/${txn.message_id}`, class: 'section-note', style: { marginLeft: '6px' }, text: 'SMS',
          'aria-label': 'Open the message behind this transaction',
        }));
      }
      row.append(merchantCell);
      row.append(h('td', {}, catChip(mapCategory(txn.category)) || h('span', { class: 't-muted', text: txn.category || '—' })));
      row.append(h('td', { class: 't-mono t-muted', text: txn.account || '—' }));
      row.append(h('td', { class: 't-right t-muted', text: txn.balance === null || txn.balance === undefined ? '—' : money(txn.balance, { currency: txn.currency }) }));
      row.append(h('td', {
        class: `t-right t-amount${txn.direction === 'credit' ? ' credit' : ''}`,
        text: `${txn.direction === 'credit' ? '+' : '−'}${money(Math.abs(Number(txn.amount) || 0), { currency: txn.currency })}`,
      }));
      tbody.append(row);
    }
    table.append(thead, tbody);
    wrap.append(table);
    return wrap;
  }

  function mapCategory(category) {
    if (!category) return null;
    const known = ['personal', 'transaction', 'order', 'promotion', 'spam'];
    return known.includes(category) ? category : null;
  }

  await load();
}
