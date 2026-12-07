/* views/settings.js — notifications, auto-clean, quiet hours, theme, density,
   blocklist, backup export/import, CSV, demo data, erase. */

import { get, post, put, del, api } from '../api.js';
import { state, cacheSettings, applyTheme, saveTheme, saveDensity, readTheme, readDensity, CATEGORIES } from '../state.js';
import {
  h, icon, iconBtn, clear, toast, toastError, confirmDialog, openDialog, skeletonCard,
  plural, money,
} from '../ui.js';

const CATEGORY_LABEL = { personal: 'Personal', transaction: 'Transactions', order: 'Orders', promotion: 'Promotions', spam: 'Spam' };

export default async function renderSettings(root) {
  const page = h('div', { class: 'page module-page' });
  root.append(page);

  const head = h('div', { class: 'page-head' });
  const titles = h('div', {});
  titles.append(h('h1', { class: 'page-title', text: 'Settings' }));
  titles.append(h('p', { class: 'page-sub', text: 'Everything here is stored in the local database. There is no account, no sync and no telemetry.' }));
  head.append(titles);
  page.append(head);

  const grid = h('div', { class: 'settings-grid' });
  page.append(grid);
  grid.append(skeletonCard(220), skeletonCard(180), skeletonCard(200));

  let settings = null;
  let saving = false;

  async function load({ quiet = false } = {}) {
    try {
      settings = await get('/settings');
      state.settings = { ...state.settings, ...settings };
      state.settingsLoaded = true;
      cacheSettings(state.settings);
      applyTheme(settings.theme || readTheme(), settings.density || readDensity());
      const [blocklist] = await Promise.all([get('/blocklist').catch(() => ({ items: [] }))]);
      state.blocklist = Array.isArray(blocklist?.items) ? blocklist.items : [];
      paint();
    } catch (err) {
      clear(grid);
      grid.append(h('div', { class: 'card', style: { padding: '18px', gridColumn: '1 / -1' } },
        h('p', { class: 'empty-title', text: 'Could not load settings' }),
        h('p', { class: 'empty-text', text: err.message || 'The service did not answer.' }),
        h('div', { class: 'empty-actions' }, h('button', { class: 'btn btn-primary', type: 'button', text: 'Try again', onclick: () => load() })),
      ));
      toastError(err, 'Could not load settings.');
    }
  }

  async function save(patchBody, { quiet = true } = {}) {
    if (saving) return;
    saving = true;
    const next = { ...settings, ...patchBody };
    try {
      const saved = await put('/settings', next);
      settings = saved && typeof saved === 'object' ? { ...next, ...saved } : next;
      state.settings = { ...state.settings, ...settings };
      cacheSettings(state.settings);
      if (!quiet) toast('Settings saved.', 'ok', { ttl: 1600 });
    } catch (err) {
      toastError(err, 'Could not save that setting.');
      await load({ quiet: true });
    } finally {
      saving = false;
    }
  }

  function card(title, iconName, rows, opts = {}) {
    const cardEl = h('div', { class: `card set-card${opts.danger ? ' danger-zone' : ''}` });
    const headEl = h('div', { class: 'set-head' });
    headEl.append(icon(iconName), h('h3', { text: title }));
    cardEl.append(headEl);
    const bodyEl = h('div', { class: 'set-body' });
    for (const row of rows) bodyEl.append(row);
    cardEl.append(bodyEl);
    return cardEl;
  }

  function setRow(label, desc, control) {
    const row = h('div', { class: 'set-row' });
    const text = h('div', { class: 'set-text' }, h('div', { class: 'set-label', text: label }));
    if (desc) text.append(h('div', { class: 'set-desc', text: desc }));
    row.append(text, h('div', { class: 'set-control' }, control));
    return row;
  }

  function toggle(checked, onChange, label) {
    const wrap = h('label', { class: 'switch' });
    const input = h('input', { type: 'checkbox', checked, 'aria-label': label });
    input.addEventListener('change', () => onChange(input.checked));
    wrap.append(input);
    return wrap;
  }

  function paint() {
    clear(grid);

    /* notifications */
    const notifRows = [];
    for (const category of CATEGORIES) {
      const enabled = settings.notifications?.[category.id] ?? category.id !== 'spam';
      notifRows.push(setRow(CATEGORY_LABEL[category.id], category.id === 'spam' ? 'Scam and blocked senders' : `Alerts for ${CATEGORY_LABEL[category.id].toLowerCase()} messages`, toggle(enabled, (value) => {
        const notifications = { ...(settings.notifications || {}), [category.id]: value };
        settings.notifications = notifications;
        save({ notifications });
      }, `Notify for ${CATEGORY_LABEL[category.id]}`)));
    }
    grid.append(card('Notifications', 'i-bell', notifRows));

    /* appearance */
    const themeSeg = h('div', { class: 'seg', role: 'group', 'aria-label': 'Theme' });
    for (const [value, label] of [['system', 'System'], ['light', 'Light'], ['dark', 'Dark']]) {
      const btn = h('button', { type: 'button', text: label, 'aria-pressed': String((settings.theme || 'system') === value) });
      btn.addEventListener('click', () => {
        settings.theme = value;
        for (const other of themeSeg.children) other.setAttribute('aria-pressed', String(other === btn));
        saveTheme(value);
        save({ theme: value });
      });
      themeSeg.append(btn);
    }
    const densitySeg = h('div', { class: 'seg', role: 'group', 'aria-label': 'Density' });
    for (const [value, label] of [['comfortable', 'Comfortable'], ['compact', 'Compact']]) {
      const btn = h('button', { type: 'button', text: label, 'aria-pressed': String((settings.density || 'comfortable') === value) });
      btn.addEventListener('click', () => {
        settings.density = value;
        for (const other of densitySeg.children) other.setAttribute('aria-pressed', String(other === btn));
        saveDensity(value);
        save({ density: value });
      });
      densitySeg.append(btn);
    }
    grid.append(card('Appearance', 'i-sun', [
      setRow('Theme', 'Follow the system, or pin light or dark for this browser', themeSeg),
      setRow('Density', 'Compact tightens rows for a bigger inbox on screen', densitySeg),
    ]));

    /* inbox policy */
    const autoClean = h('select', { class: 'select', 'aria-label': 'Auto-clean promotions after' });
    for (const [value, label] of [[0, 'Off'], [7, '7 days'], [14, '14 days'], [30, '30 days'], [90, '90 days']]) {
      autoClean.append(h('option', { value: String(value), text: label, selected: Number(settings.auto_clean_days || 0) === value }));
    }
    autoClean.addEventListener('change', () => save({ auto_clean_days: Number(autoClean.value) }, { quiet: false }));

    const quietFrom = hourSelect(settings.quiet_hours?.[0] ?? 22, 'Quiet hours start');
    const quietTo = hourSelect(settings.quiet_hours?.[1] ?? 7, 'Quiet hours end');
    const onQuiet = () => save({ quiet_hours: [Number(quietFrom.value), Number(quietTo.value)] }, { quiet: false });
    quietFrom.addEventListener('change', onQuiet);
    quietTo.addEventListener('change', onQuiet);
    const quietWrap = h('div', { style: { display: 'flex', alignItems: 'center', gap: '6px' } }, quietFrom, h('span', { class: 'hint', text: 'to' }), quietTo);

    grid.append(card('Inbox policy', 'i-sliders', [
      setRow('Auto-clean promotions', 'Silently archive promotional messages older than this', autoClean),
      setRow('Quiet hours', 'No alerts between these hours', quietWrap),
    ]));

    /* blocklist */
    const blockInput = h('input', { class: 'input mono', placeholder: 'VM-SPAMMER or +919876543210', 'aria-label': 'Address to block' });
    const blockBtn = h('button', { type: 'button', class: 'btn btn-sm btn-primary', text: 'Block' });
    const blockRow = h('div', { class: 'field', style: { marginBottom: '6px' } });
    const blockFormRow = h('div', { style: { display: 'flex', gap: '6px' } }, blockInput, blockBtn);
    blockRow.append(h('label', { text: 'Add an address' }), blockFormRow);
    blockBtn.addEventListener('click', async () => {
      const address = blockInput.value.trim();
      if (!address) {
        blockInput.focus();
        return;
      }
      blockBtn.disabled = true;
      try {
        const res = await post('/blocklist', { address });
        state.blocklist = Array.isArray(res?.items) ? res.items : [...state.blocklist, address];
        blockInput.value = '';
        toast(`${address} blocked.`, 'ok');
        paint();
      } catch (err) {
        toastError(err, 'Could not block that address.');
      } finally {
        blockBtn.disabled = false;
      }
    });
    blockInput.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') {
        event.preventDefault();
        blockBtn.click();
      }
    });
    const blockList = h('div', { class: 'block-list' });
    if (!state.blocklist.length) {
      blockList.append(h('p', { class: 'hint', text: 'Nobody is blocked. Spam still gets sorted; blocking drops it entirely.' }));
    } else {
      for (const address of state.blocklist) {
        const chip = h('span', { class: 'block-chip' });
        chip.append(h('span', { text: address }));
        chip.append(iconBtn('i-close', `Unblock ${address}`, async () => {
          try {
            await del(`/blocklist/${encodeURIComponent(address)}`);
            state.blocklist = state.blocklist.filter((a) => a !== address);
            toast(`${address} unblocked.`, 'ok');
            paint();
          } catch (err) {
            toastError(err, 'Could not unblock that address.');
          }
        }));
        blockList.append(chip);
      }
    }
    grid.append(card('Blocked senders', 'i-block', [blockRow, blockList]));

    /* backup */
    const passInput = h('input', { class: 'input', type: 'password', placeholder: 'Backup password', 'aria-label': 'Backup password', autocomplete: 'new-password' });
    const exportBtn = h('button', { type: 'button', class: 'btn btn-primary', text: 'Export' });
    const exportRow = h('div', { style: { display: 'flex', gap: '6px' } }, passInput, exportBtn);
    exportBtn.addEventListener('click', async () => {
      const password = passInput.value;
      if (password.length < 6) {
        passInput.focus();
        toast('Use a password of at least 6 characters — it encrypts the archive.', 'err');
        return;
      }
      exportBtn.disabled = true;
      exportBtn.setAttribute('aria-busy', 'true');
      try {
        const res = await post('/backup/export', { password });
        const info = h('div', { style: { display: 'flex', flexDirection: 'column', gap: '8px' } });
        info.append(h('p', { class: 'hint', text: `Encrypted ${plural(res?.bytes ?? 0, 'byte')} to ${res?.file || '.smsgrid-backup'}. Keep the password: without it this archive cannot be restored.` }));
        if (res?.sha256) info.append(h('p', { class: 'hint mono', style: { fontSize: '11px', wordBreak: 'break-all' }, text: `sha256 ${res.sha256}` }));
        info.append(h('a', {
          class: 'btn btn-primary', href: res?.download_url || '/api/backup/download', download: res?.file || '.smsgrid-backup',
          onclick: () => toast('Download started.', 'ok', { ttl: 2000 }),
        }, icon('i-download', 'icon-sm'), h('span', { text: 'Download archive' })));
        openDialog({ title: 'Backup created', body: info, actions: [{ label: 'Done', primary: true }] });
        passInput.value = '';
      } catch (err) {
        toastError(err, 'Could not export a backup.');
      } finally {
        exportBtn.disabled = false;
        exportBtn.removeAttribute('aria-busy');
      }
    });

    const importPass = h('input', { class: 'input', type: 'password', placeholder: 'Archive password', 'aria-label': 'Password of the archive', autocomplete: 'current-password' });
    const fileInput = h('input', { type: 'file', class: 'input', accept: '.smsgrid-backup,application/octet-stream', 'aria-label': 'Backup file', style: { paddingTop: '6px', height: 'auto' } });
    const importBtn = h('button', { type: 'button', class: 'btn', text: 'Restore' });
    const importRow = h('div', { style: { display: 'flex', flexDirection: 'column', gap: '6px' } });
    importRow.append(importPass, fileInput, h('div', {}, importBtn));
    importBtn.addEventListener('click', async () => {
      const file = fileInput.files?.[0];
      if (!file) {
        fileInput.focus();
        toast('Choose a .smsgrid-backup file first.', 'err');
        return;
      }
      if (!importPass.value) {
        importPass.focus();
        toast('The archive password is required.', 'err');
        return;
      }
      const ok = await confirmDialog({
        title: 'Restore this backup?',
        text: 'Messages and rules from the archive are merged into this database. Duplicates are skipped by external id.',
        confirmLabel: 'Restore',
      });
      if (!ok) return;
      importBtn.disabled = true;
      importBtn.setAttribute('aria-busy', 'true');
      try {
        const buffer = await file.arrayBuffer();
        const bytes = new Uint8Array(buffer);
        let binary = '';
        const chunk = 0x8000;
        for (let i = 0; i < bytes.length; i += chunk) {
          binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
        }
        const content_b64 = btoa(binary);
        const res = await post('/backup/import', { password: importPass.value, content_b64 });
        const imported = res?.imported || {};
        toast(`Restored ${plural(imported.messages ?? 0, 'message')}.`, 'ok');
        importPass.value = '';
        fileInput.value = '';
        window.__smsgridRefresh?.({ quiet: true });
      } catch (err) {
        toastError(err, 'Could not restore that archive.');
      } finally {
        importBtn.disabled = false;
        importBtn.removeAttribute('aria-busy');
      }
    });

    grid.append(card('Backup', 'i-shield', [
      h('div', { class: 'field', style: { marginTop: '10px' } }, h('label', { text: 'Export an encrypted archive' }), exportRow),
      h('div', { class: 'field', style: { marginTop: '14px' } }, h('label', { text: 'Restore from an archive' }), importRow),
      setRow('Raw CSV', 'Every message as CSV, for a spreadsheet', h('a', { class: 'btn btn-sm', href: '/api/export/csv', download: 'smsgrid-messages.csv' }, icon('i-download', 'icon-sm'), h('span', { text: 'Download' }))),
    ]));

    /* data */
    const seedBtn = h('button', { type: 'button', class: 'btn btn-sm', text: 'Load demo inbox' });
    seedBtn.addEventListener('click', async () => {
      seedBtn.disabled = true;
      seedBtn.setAttribute('aria-busy', 'true');
      try {
        const res = await post('/dev/seed', { force: false });
        toast(`Loaded ${res?.seeded ?? res?.messages ?? 0} demo messages.`, 'ok');
        window.__smsgridRefresh?.({ quiet: true });
      } catch (err) {
        toastError(err, 'Could not load demo data.');
      } finally {
        seedBtn.disabled = false;
        seedBtn.removeAttribute('aria-busy');
      }
    });
    const resetBtn = h('button', { type: 'button', class: 'btn btn-sm btn-danger', text: 'Erase everything' });
    resetBtn.addEventListener('click', async () => {
      const ok = await confirmDialog({
        title: 'Erase all messages?',
        text: 'Every message, thread, code, reminder, delivery, transaction and custom rule is deleted. Settings are kept. This cannot be undone.',
        confirmLabel: 'Erase everything',
        danger: true,
        requireText: 'RESET',
      });
      if (!ok) return;
      try {
        await post('/dev/reset', { confirm: 'RESET' });
        toast('Everything erased.', 'ok');
        window.__smsgridRefresh?.({ quiet: true });
        setTimeout(() => window.__smsgridNavigate?.('/'), 500);
      } catch (err) {
        toastError(err, 'Could not erase the database.');
      }
    });
    grid.append(card('Data', 'i-refresh', [
      setRow('Demo inbox', 'Seeds the bundled Indian bank, courier, promo and spam sample — idempotent', seedBtn),
      setRow('Erase everything', 'Wipes every row. Settings survive; messages do not.', resetBtn),
    ], { danger: false }));

    /* about */
    const version = state.health?.version || '1.0.0';
    grid.append(card('About', 'i-info', [
      setRow('SMSGrid', 'An open-source rebuild of Microsoft SMS Organizer, MIT licensed', h('span', { class: 'mono hint', text: `v${version}` })),
      setRow('Storage', 'SQLite on this machine, FTS5 index for search', h('span', { class: 'hint', text: 'local only' })),
      setRow('Offline', 'The UI shell is cached; the API is always live', h('span', { class: 'hint', text: 'PWA' })),
    ]));
  }

  function hourSelect(value, label) {
    const select = h('select', { class: 'select', 'aria-label': label });
    for (let hour = 0; hour < 24; hour += 1) {
      const text = `${String(hour).padStart(2, '0')}:00`;
      select.append(h('option', { value: String(hour), text, selected: Number(value) === hour }));
    }
    return select;
  }

  await load();
}
