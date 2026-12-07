/* views/rules.js — shipped counts, user-rule CRUD, live classify tester. */

import { get, post, del, qs } from '../api.js';
import {
  h, icon, iconBtn, clear, catChip, toast, toastError, emptyState, skeletonCard, debounce,
  plural, confirmDialog,
} from '../ui.js';

const CATEGORIES = ['personal', 'transaction', 'order', 'promotion', 'spam'];
const SAMPLE = 'Dear Customer, INR 1,250.00 has been debited from A/c XX4321 on 12-12-2026 to VPA swiggy@axisbank. Avl Bal INR 12,345.67.';

export default async function renderRules(root) {
  const page = h('div', { class: 'page module-page' });
  root.append(page);

  const head = h('div', { class: 'page-head' });
  const titles = h('div', {});
  titles.append(h('h1', { class: 'page-title', text: 'Rules' }));
  titles.append(h('p', { class: 'page-sub', text: 'The classifier is a set of weighted patterns, not a black box. Add your own rules, and test any text against the whole set before you trust it.' }));
  head.append(titles);
  const actions = h('div', { class: 'page-actions' });
  actions.append(h('button', { type: 'button', class: 'btn', text: 'Refresh', onclick: () => load({ quiet: false }) }));
  head.append(actions);
  page.append(head);

  const statsRow = h('div', { class: 'grid grid-kpi' });
  page.append(statsRow);

  const shippedSection = h('div', { class: 'section' });
  page.append(shippedSection);

  const twoCol = h('div', { class: 'rules-two section' });
  const userSection = h('div', {});
  const testerSection = h('div', {});
  twoCol.append(userSection, testerSection);
  page.append(twoCol);

  let data = null;

  async function load({ quiet = false } = {}) {
    if (!quiet) {
      statsRow.replaceChildren(skeletonCard(70), skeletonCard(70), skeletonCard(70), skeletonCard(70));
      shippedSection.replaceChildren(skeletonCard(160));
      userSection.replaceChildren(skeletonCard(200));
    }
    try {
      data = await get('/rules');
      paintStats();
      paintShipped();
      paintUser();
      if (!testerSection.childElementCount) paintTester();
    } catch (err) {
      clear(statsRow);
      shippedSection.replaceChildren(emptyState({
        iconName: 'i-alert',
        title: 'Could not load rules',
        text: err.message || 'The service did not answer.',
        actions: [{ label: 'Try again', primary: true, onClick: () => load() }],
      }));
      toastError(err, 'Could not load rules.');
    }
  }

  function paintStats() {
    const counts = data?.counts || {};
    const shipped = data?.shipped || {};
    const senders = Array.isArray(shipped.senders) ? shipped.senders.length : Number(counts.senders || 0);
    const bodyRules = Array.isArray(shipped.body) ? shipped.body.length : Number(counts.body || 0);
    const userRules = Array.isArray(data?.user) ? data.user.length : Number(counts.user || 0);
    clear(statsRow);
    statsRow.append(
      stat(senders, 'sender patterns', 'i-mail'),
      stat(bodyRules, 'body patterns', 'i-sliders'),
      stat(userRules, 'your rules', 'i-star'),
      stat(negationCount(), 'negations', 'i-shield'),
    );
  }

  function negationCount() {
    const shipped = data?.shipped || {};
    if (Array.isArray(shipped.negations)) return shipped.negations.length;
    return Number(data?.counts?.negations || 0);
  }

  function stat(value, label, iconName) {
    const card = h('div', { class: 'card rule-stat' });
    card.append(h('div', { class: 'kpi-label' }, icon(iconName, 'icon-sm'), h('span', { text: 'shipped' })));
    card.append(h('div', { class: 'rule-stat-value', text: String(value) }));
    card.append(h('div', { class: 'rule-stat-label', text: label }));
    return card;
  }

  function paintShipped() {
    const shipped = data?.shipped || {};
    clear(shippedSection);
    const headEl = h('div', { class: 'section-head' });
    headEl.append(h('h2', { class: 'section-title', text: 'Shipped rules' }));
    headEl.append(h('span', { class: 'section-note', text: 'read-only — these live in smsgrid/data/rules.json' }));
    shippedSection.append(headEl);

    const sections = [
      ['senders', 'Sender headers', 'Match the address, case-folded. A hit adds its weight plus a confidence bonus.'],
      ['body', 'Body patterns', 'Case-insensitive regex over the message body.'],
      ['negations', 'Negations', 'Negative weights that push away from a category.'],
    ];
    const grid = h('div', { class: 'grid', style: { gridTemplateColumns: 'repeat(auto-fit, minmax(280px, 1fr))' } });
    for (const [key, title, note] of sections) {
      const rules = Array.isArray(shipped[key]) ? shipped[key] : [];
      const card = h('div', { class: 'card' });
      const cardHead = h('div', { class: 'set-head' });
      cardHead.append(icon('i-sliders'), h('h3', { text: title }), h('span', { class: 'section-note', style: { marginLeft: 'auto' }, text: String(rules.length) }));
      card.append(cardHead);
      const list = h('div', { style: { padding: '6px 10px 10px', display: 'flex', flexDirection: 'column', gap: '4px', maxHeight: '340px', overflowY: 'auto' } });
      if (!rules.length) list.append(h('p', { class: 'hint', style: { padding: '8px 6px' }, text: 'None in this category.' }));
      for (const rule of rules.slice(0, 60)) {
        const row = h('div', { style: { display: 'flex', alignItems: 'center', gap: '8px', padding: '5px 6px', borderRadius: '6px' } });
        row.append(catChip(rule.category || 'personal'));
        const code = h('code', {
          class: 'mono', style: { fontSize: '11.5px', flex: '1 1 auto', minWidth: '0', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', color: 'var(--text-2)' },
          text: rule.pattern, title: rule.pattern,
        });
        row.append(code);
        if (rule.weight !== undefined) row.append(h('span', { class: 'num section-note', style: { flex: 'none' }, text: `${rule.weight > 0 ? '+' : ''}${Number(rule.weight).toFixed(1)}` }));
        list.append(row);
      }
      card.append(list);
      card.append(h('p', { class: 'section-note', style: { padding: '0 16px 12px' }, text: note }));
      grid.append(card);
    }
    shippedSection.append(grid);
  }

  function paintUser() {
    clear(userSection);
    const user = Array.isArray(data?.user) ? data.user : [];

    const addCard = h('div', { class: 'card', style: { marginBottom: '12px' } });
    const addHead = h('div', { class: 'set-head' });
    addHead.append(icon('i-plus'), h('h3', { text: 'Add a rule' }));
    addCard.append(addHead);
    const form = h('form', { class: 'set-body', autocomplete: 'off' });
    const kindSelect = h('select', { class: 'select', name: 'kind', 'aria-label': 'Rule kind' },
      h('option', { value: 'sender', text: 'Sender pattern' }),
      h('option', { value: 'body', text: 'Body pattern' }),
    );
    const patternInput = h('input', { class: 'input mono', name: 'pattern', placeholder: 'e.g. ^AD-MYNTRA$', 'aria-label': 'Pattern', spellcheck: 'false' });
    const catSelect = h('select', { class: 'select', name: 'category', 'aria-label': 'Category' });
    for (const category of CATEGORIES) catSelect.append(h('option', { value: category, text: category }));
    const weightInput = h('input', { class: 'input num', name: 'weight', type: 'number', step: '0.5', min: '-20', max: '20', value: '9', 'aria-label': 'Weight' });
    form.append(h('div', { class: 'form-row' },
      field('Kind', kindSelect),
      field('Pattern (regex)', patternInput),
      field('Category', catSelect),
      field('Weight', weightInput),
    ));
    form.append(h('p', { class: 'field-hint', style: { marginTop: '8px' }, text: 'User rules run before the shipped set with a weight of 9 by default, so they win. Patterns are Python regular expressions.' }));
    const submitBtn = h('button', { type: 'submit', class: 'btn btn-primary', style: { marginTop: '10px' }, text: 'Add rule' });
    form.append(submitBtn);
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      const pattern = patternInput.value.trim();
      if (!pattern) {
        patternInput.focus();
        toast('A pattern is required.', 'err');
        return;
      }
      submitBtn.disabled = true;
      submitBtn.setAttribute('aria-busy', 'true');
      try {
        await post('/rules', {
          kind: kindSelect.value,
          pattern,
          category: catSelect.value,
          weight: Number(weightInput.value) || 9,
        });
        toast('Rule added.', 'ok');
        patternInput.value = '';
        await load({ quiet: true });
      } catch (err) {
        toastError(err, 'Could not add that rule.');
      } finally {
        submitBtn.disabled = false;
        submitBtn.removeAttribute('aria-busy');
      }
    });
    addCard.append(form);
    userSection.append(addCard);

    const listCard = h('div', { class: 'card' });
    const listHead = h('div', { class: 'set-head' });
    listHead.append(icon('i-star'), h('h3', { text: 'Your rules' }), h('span', { class: 'section-note', style: { marginLeft: 'auto' }, text: String(user.length) }));
    listCard.append(listHead);
    if (!user.length) {
      listCard.append(h('div', { style: { padding: '18px 16px' } },
        h('p', { class: 'hint', text: 'No custom rules yet. Moving a conversation to another category in the inbox writes one of these for you.' })));
    } else {
      const table = h('table', { class: 'table', style: { minWidth: '0' } });
      const thead = h('thead');
      const hr = h('tr');
      for (const label of ['Kind', 'Pattern', 'Category', 'Weight', '']) hr.append(h('th', { scope: 'col', text: label }));
      thead.append(hr);
      const tbody = h('tbody');
      for (const rule of user) {
        const row = h('tr');
        row.append(h('td', { class: 't-muted', text: rule.kind }));
        row.append(h('td', { class: 't-mono', text: rule.pattern }));
        row.append(h('td', {}, catChip(rule.category)));
        row.append(h('td', { class: 't-right num', text: String(rule.weight ?? 9) }));
        const cell = h('td', { style: { width: '40px', textAlign: 'right' } });
        cell.append(iconBtn('i-trash', `Delete rule ${rule.pattern}`, async () => {
          const ok = await confirmDialog({
            title: 'Delete this rule?',
            text: `The pattern ${rule.pattern} will stop directing messages to ${rule.category}.`,
            confirmLabel: 'Delete rule',
            danger: true,
          });
          if (!ok) return;
          try {
            await del(`/rules/${rule.id}`);
            toast('Rule deleted.', 'ok');
            await load({ quiet: true });
          } catch (err) {
            toastError(err, 'Could not delete that rule.');
          }
        }, { class: 'icon-btn' }));
        row.append(cell);
        tbody.append(row);
      }
      table.append(thead, tbody);
      const wrap = h('div', { class: 'table-wrap', style: { border: '0', boxShadow: 'none', borderRadius: '0' } }, table);
      listCard.append(wrap);
    }
    userSection.append(listCard);
  }

  function field(label, control) {
    const wrap = h('div', { class: 'field' });
    const id = `f-${Math.random().toString(36).slice(2, 8)}`;
    control.id = id;
    wrap.append(h('label', { for: id, text: label }), control);
    return wrap;
  }

  function paintTester() {
    clear(testerSection);
    const card = h('div', { class: 'card' });
    const headEl = h('div', { class: 'set-head' });
    headEl.append(icon('i-command'), h('h3', { text: 'Test the classifier' }));
    headEl.append(h('span', { class: 'section-note', style: { marginLeft: 'auto' }, text: 'POST /api/classify' }));
    card.append(headEl);

    const form = h('div', { class: 'set-body' });
    const senderInput = h('input', { class: 'input mono', placeholder: 'VM-HDFCBANK', value: 'VM-HDFCBANK', 'aria-label': 'Sender address', spellcheck: 'false' });
    form.append(field('Sender', senderInput));
    const bodyArea = h('textarea', { class: 'textarea', 'aria-label': 'Message body', spellcheck: 'false' });
    bodyArea.value = SAMPLE;
    const fieldWrap = h('div', { class: 'field', style: { marginTop: '8px' } });
    fieldWrap.append(h('label', { text: 'Message body' }), bodyArea);
    form.append(fieldWrap);
    const footer = h('div', { style: { display: 'flex', gap: '8px', marginTop: '10px', alignItems: 'center' } });
    const runBtn = h('button', { type: 'button', class: 'btn btn-primary', text: 'Classify' });
    const sampleBtn = h('button', { type: 'button', class: 'btn btn-sm btn-ghost', text: 'Load a sample' });
    footer.append(runBtn, sampleBtn);
    form.append(footer);
    card.append(form);

    const out = h('div', { class: 'tester-out' });
    out.append(h('p', { class: 'hint', text: 'Run a message through the same engine the inbox uses, and see the scores and every pattern that matched.' }));
    card.append(out);
    testerSection.append(card);

    let controller = null;
    const run = async () => {
      const body = bodyArea.value.trim();
      if (!body) {
        bodyArea.focus();
        toast('Paste a message body first.', 'err');
        return;
      }
      if (controller) controller.abort();
      controller = new AbortController();
      runBtn.disabled = true;
      runBtn.setAttribute('aria-busy', 'true');
      out.replaceChildren(h('div', { style: { display: 'flex', alignItems: 'center', gap: '8px' } }, h('span', { class: 'spinner' }), h('span', { class: 'hint', text: 'Classifying…' })));
      try {
        const result = await post('/classify', {
          sender: senderInput.value.trim(),
          body,
          apply_user_rules: true,
        }, { signal: controller.signal });
        renderResult(result);
      } catch (err) {
        if (err.name === 'AbortError') return;
        out.replaceChildren(h('p', { class: 'hint', text: err.message || 'Could not classify that text.' }));
        toastError(err, 'Could not classify that text.');
      } finally {
        runBtn.disabled = false;
        runBtn.removeAttribute('aria-busy');
      }
    };
    runBtn.addEventListener('click', run);
    sampleBtn.addEventListener('click', () => {
      const samples = [
        { sender: 'VM-HDFCBANK', body: SAMPLE },
        { sender: 'AD-AMZNIN', body: 'Your order has been shipped and will be delivered by Amazon on 14 Dec. Track at amzn.to/x' },
        { sender: 'AD-FLPKRT', body: 'BIG SALE! 70% OFF on fashion. Shop now and use code SAVE70. Limited time offer. Unsubscribe reply STOP' },
        { sender: 'AD-KNOWNOTP', body: 'URGENT: Your KYC is expiring. Share your OTP and bank details now to avoid account closure. Do not ignore.' },
        { sender: '+919812345678', body: 'Hi, are we still meeting at 7 for dinner tonight?' },
      ];
      const pick = samples[Math.floor(Math.random() * samples.length)];
      senderInput.value = pick.sender;
      bodyArea.value = pick.body;
      run();
    });
    const debouncedRun = debounce(run, 420);
    bodyArea.addEventListener('input', debouncedRun);
    senderInput.addEventListener('input', debouncedRun);
  }

  function renderResult(result) {
    const out = testerSection.querySelector('.tester-out');
    clear(out);
    const verdict = h('div', { class: 'tester-verdict' });
    verdict.append(catChip(result.category));
    verdict.append(h('span', { class: 'section-note num', text: `${Math.round((result.confidence || 0) * 100)}% confidence` }));
    if (result.reason) verdict.append(h('span', { class: 'section-note', text: `· ${result.reason}` }));
    out.append(verdict);

    const scores = Object.entries(result.scores || {}).sort((a, b) => b[1] - a[1]);
    if (scores.length) {
      const max = Math.max(...scores.map(([, v]) => Number(v) || 0), 0.001);
      const list = h('div', { class: 'score-list' });
      for (const [category, score] of scores) {
        const line = h('div', { class: `score-line cat-${category}` });
        line.append(h('span', { class: 'score-name', text: category }));
        const track = h('div', { class: 'score-track' });
        track.append(h('span', { class: 'score-fill', style: { width: `${Math.max(2, (Number(score) / max) * 100)}%` } }));
        line.append(track, h('span', { class: 'score-val num', text: Number(score).toFixed(1) }));
        list.append(line);
      }
      out.append(list);
    }

    const evidence = Array.isArray(result.evidence) ? result.evidence : [];
    if (evidence.length) {
      const list = h('div', { class: 'evidence-list' });
      for (const item of evidence.slice(0, 10)) {
        const row = h('div', { class: `evidence cat-${item.category}` });
        row.append(h('span', { class: 'evidence-kind', text: item.kind || 'rule' }));
        const middle = h('div', { class: 'evidence-body' });
        middle.append(h('code', { text: item.pattern || '' }));
        if (item.match) middle.append(h('span', { class: 'section-note', text: `matched “${item.match}”` }));
        row.append(middle);
        row.append(h('span', { class: 'evidence-weight num', text: `${item.weight > 0 ? '+' : ''}${Number(item.weight).toFixed(1)}` }));
        list.append(row);
      }
      out.append(list);
    } else {
      out.append(h('p', { class: 'hint', text: 'No pattern matched — it fell through to the default category at low confidence.' }));
    }

    const extracted = result.extracted;
    if (extracted) {
      const bits = [];
      if (extracted.codes?.length) bits.push(`code ${extracted.codes[0].code}`);
      if (extracted.transaction) bits.push(`transaction ${extracted.transaction.direction} ${extracted.transaction.amount}`);
      if (extracted.reminder) bits.push(`reminder “${extracted.reminder.title}”`);
      if (extracted.delivery) bits.push(`delivery ${extracted.delivery.status || extracted.delivery.courier}`);
      if (bits.length) out.append(h('p', { class: 'hint', text: `Extracted: ${bits.join(', ')}.` }));
    }
  }

  await load();
}
