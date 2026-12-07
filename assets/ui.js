/* ui.js — DOM helpers, formatters, toasts, skeletons, empty states, dialogs. */

/* ---------------- element factory ---------------- */

const SVG_NS = 'http://www.w3.org/2000/svg';

export function h(tag, props, ...children) {
  const node = document.createElement(tag);
  applyProps(node, props);
  appendAll(node, children);
  return node;
}

export function s(tag, props, ...children) {
  const node = document.createElementNS(SVG_NS, tag);
  if (props) {
    for (const [key, value] of Object.entries(props)) {
      if (key === 'class') node.setAttribute('class', value);
      else if (key.startsWith('on') && typeof value === 'function') node.addEventListener(key.slice(2).toLowerCase(), value);
      else if (value !== null && value !== undefined && value !== false) node.setAttribute(key, String(value));
    }
  }
  appendAll(node, children);
  return node;
}

function appendAll(node, children) {
  for (const child of children.flat(6)) {
    if (child === null || child === undefined || child === false || child === true) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
}

function applyProps(node, props) {
  if (!props) return;
  for (const [key, value] of Object.entries(props)) {
    if (value === null || value === undefined || value === false) continue;
    switch (key) {
      case 'class':
        node.className = value;
        break;
      case 'html':
        node.innerHTML = value; // only for strings this module authored
        break;
      case 'text':
        node.textContent = String(value);
        break;
      case 'dataset':
        for (const [k, v] of Object.entries(value)) if (v !== null && v !== undefined) node.dataset[k] = String(v);
        break;
      case 'style':
        if (typeof value === 'string') {
          node.style.cssText = value;
        } else {
          for (const [k, v] of Object.entries(value)) {
            if (v === null || v === undefined) continue;
            // setProperty() only understands CSS property names, so a caller
            // writing {flexDirection: 'column'} was silently dropped — many
            // layouts quietly rendered as the CSS default. Accept camelCase
            // (the form every call site already uses) by converting it.
            const prop = k.startsWith('--') || k.includes('-')
              ? k
              : k.replace(/[A-Z]/g, (m) => `-${m.toLowerCase()}`);
            node.style.setProperty(prop, String(v));
          }
        }
        break;
      case 'value':
      case 'checked':
      case 'disabled':
      case 'selected':
      case 'hidden':
      case 'open':
        node[key] = value;
        break;
      case 'ref':
        break;
      default:
        if (key.startsWith('on') && typeof value === 'function') {
          node.addEventListener(key.slice(2).toLowerCase(), value);
        } else {
          node.setAttribute(key, value === true ? '' : String(value));
        }
    }
  }
}

/** Inline sprite icon. */
export function icon(name, cls = '') {
  const svg = document.createElementNS(SVG_NS, 'svg');
  svg.setAttribute('class', `icon${cls ? ` ${cls}` : ''}`);
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('focusable', 'false');
  const use = document.createElementNS(SVG_NS, 'use');
  use.setAttribute('href', `#${name}`);
  svg.append(use);
  return svg;
}

export function iconBtn(name, label, onClick, opts = {}) {
  const btn = h('button', {
    type: 'button',
    class: `icon-btn${opts.class ? ` ${opts.class}` : ''}`,
    'aria-label': label,
    title: opts.title || label,
    onclick: onClick,
  });
  if (opts.pressed !== undefined) btn.setAttribute('aria-pressed', String(opts.pressed));
  if (opts.disabled) btn.disabled = true;
  btn.append(icon(name));
  return btn;
}

export function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  }[ch]));
}

export function clear(node) {
  node.replaceChildren();
  return node;
}

export function debounce(fn, ms = 200) {
  let timer = 0;
  const wrapped = (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => fn(...args), ms);
  };
  wrapped.cancel = () => clearTimeout(timer);
  wrapped.flush = (...args) => {
    clearTimeout(timer);
    fn(...args);
  };
  return wrapped;
}

/* ---------------- formatting ---------------- */

const moneyFmt = new Intl.NumberFormat('en-IN', { minimumFractionDigits: 0, maximumFractionDigits: 2 });
const compactFmt = new Intl.NumberFormat('en-IN', { notation: 'compact', maximumFractionDigits: 1 });

export const CURRENCY_SYMBOL = { INR: '₹', USD: '$', EUR: '€', GBP: '£' };

export function symbolFor(currency) {
  return CURRENCY_SYMBOL[currency] || (currency ? `${currency} ` : '₹');
}

/** ₹1,250.50 — tabular. Options: { sign: '+', compact: false, currency: 'INR' } */
export function money(amount, opts = {}) {
  const value = Number(amount);
  if (!Number.isFinite(value)) return '—';
  const abs = Math.abs(value);
  const body = opts.compact && abs >= 100000 ? compactFmt.format(value) : moneyFmt.format(value);
  const sign = opts.sign ? `${opts.sign}` : value < 0 ? '−' : '';
  return `${sign}${symbolFor(opts.currency)}${body}`;
}

export function plural(n, one, many = `${one}s`) {
  return `${n} ${n === 1 ? one : many}`;
}

const DAY = 86400000;
const startOfDay = (d) => {
  const copy = new Date(d);
  copy.setHours(0, 0, 0, 0);
  return copy.getTime();
};

/** Absolute, human, local: "12 Dec 2026, 4:31 pm" */
export function absoluteTime(ms) {
  if (!ms) return '';
  const d = new Date(Number(ms));
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleString('en-IN', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
    hour12: true,
  });
}

export function absoluteDate(ms) {
  if (!ms) return '';
  const d = new Date(Number(ms));
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' });
}

export function clockTime(ms) {
  if (!ms) return '';
  const d = new Date(Number(ms));
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleTimeString('en-IN', { hour: 'numeric', minute: '2-digit', hour12: true });
}

/** Short relative label for list rows: now / 2m / 3h / Yesterday / Mon / 12 Dec */
export function relativeTime(ms, now = Date.now()) {
  const value = Number(ms);
  if (!value) return '';
  const diff = now - value;
  if (diff < 0) {
    const ahead = -diff;
    if (ahead < 60000) return 'now';
    if (ahead < 3600000) return `in ${Math.round(ahead / 60000)}m`;
    if (ahead < DAY) return `in ${Math.round(ahead / 3600000)}h`;
    return absoluteDate(value);
  }
  if (diff < 45000) return 'now';
  if (diff < 3600000) return `${Math.max(1, Math.floor(diff / 60000))}m`;
  const today = startOfDay(new Date(now));
  const day = startOfDay(new Date(value));
  const days = Math.round((today - day) / DAY);
  if (days === 0) return `${Math.floor(diff / 3600000)}h`;
  if (days === 1) return 'Yesterday';
  if (days < 7) return new Date(value).toLocaleDateString('en-IN', { weekday: 'short' });
  const d = new Date(value);
  const sameYear = d.getFullYear() === new Date(now).getFullYear();
  return d.toLocaleDateString('en-IN', { day: 'numeric', month: 'short', ...(sameYear ? {} : { year: '2-digit' }) });
}

/** "in 12m", "in 3h", "2h ago", "tomorrow", "overdue by 2h" */
export function dueLabel(ms, now = Date.now()) {
  const value = Number(ms);
  if (!value) return 'No due date';
  const diff = value - now;
  const abs = Math.abs(diff);
  if (abs < 60000) return diff >= 0 ? 'due now' : 'just overdue';
  const mins = Math.round(abs / 60000);
  const hours = Math.round(abs / 3600000);
  const days = Math.round(abs / DAY);
  let unit;
  if (mins < 60) unit = `${mins}m`;
  else if (hours < 36) unit = `${hours}h`;
  else unit = `${days}d`;
  if (diff >= 0) return days <= 1 && hours >= 20 ? 'tomorrow' : `in ${unit}`;
  return `overdue by ${unit}`;
}

export function countdown(ms, now = Date.now()) {
  const diff = Math.max(0, Number(ms) - now);
  const total = Math.floor(diff / 1000);
  const m = Math.floor(total / 60);
  const sec = total % 60;
  if (m >= 60) {
    const hrs = Math.floor(m / 60);
    return `${hrs}h ${m % 60}m`;
  }
  return `${String(m).padStart(2, '0')}:${String(sec).padStart(2, '0')}`;
}

/** First letters of a sender for the avatar. Handles VM-HDFCBANK, +919876543210. */
export function initials(name, address = '') {
  const source = (name || '').trim() || (address || '').trim();
  if (!source) return '?';
  const cleaned = source.replace(/^(VM|AD|JD|AX|CP|TA|MM|BZ|GOVT|BP)-/i, '').replace(/[^A-Za-z0-9 +]/g, ' ').trim();
  const words = cleaned.split(/\s+/).filter(Boolean);
  if (words.length >= 2) return (words[0][0] + words[1][0]).toUpperCase();
  const single = words[0] || source;
  if (/^\+?\d+$/.test(single)) return single.slice(-2);
  // Bank-style headers read better as two letters of the name part.
  const bare = single.replace(/^[^A-Za-z0-9]+/, '');
  return bare.slice(0, 2).toUpperCase();
}

const AVATAR_PALETTE = [
  { bg: '#2f6fd0', ink: '#ffffff', dark: '#8fbaf2' },
  { bg: '#1f7a5c', ink: '#ffffff', dark: '#7fd7b6' },
  { bg: '#86562a', ink: '#ffffff', dark: '#e0b183' },
  { bg: '#6a48c4', ink: '#ffffff', dark: '#bda6f4' },
  { bg: '#a63b52', ink: '#ffffff', dark: '#f2a2b3' },
  { bg: '#0f6f86', ink: '#ffffff', dark: '#83d3e4' },
  { bg: '#5a6b12', ink: '#ffffff', dark: '#c3d47a' },
  { bg: '#8d3f9e', ink: '#ffffff', dark: '#e0a8ec' },
  { bg: '#b14c1c', ink: '#ffffff', dark: '#f0ac86' },
  { bg: '#3a5fa8', ink: '#ffffff', dark: '#9db9ee' },
];

export function hashString(value) {
  let hash = 2166136261;
  for (let i = 0; i < value.length; i += 1) {
    hash ^= value.charCodeAt(i);
    hash = Math.imul(hash, 16777619);
  }
  return hash >>> 0;
}

export function avatarColor(address) {
  const key = String(address || 'unknown').toLowerCase();
  return AVATAR_PALETTE[hashString(key) % AVATAR_PALETTE.length];
}

export function avatar(name, address, opts = {}) {
  const colour = avatarColor(address || name);
  const node = h('span', {
    class: `avatar${opts.large ? ' avatar-lg' : ''}`,
    'aria-hidden': 'true',
    style: { '--av-bg': colour.bg, '--av-ink': colour.ink, '--av-ink-dark': colour.dark },
    text: initials(name, address),
  });
  return node;
}

export function catChip(category, opts = {}) {
  if (!category) return null;
  const chip = h('span', { class: `cat-chip cat-${category}`, text: opts.label || CATEGORY_TEXT(category) });
  if (opts.count !== undefined) chip.append(h('span', { class: 'num', text: String(opts.count) }));
  return chip;
}

function CATEGORY_TEXT(category) {
  return { personal: 'Personal', transaction: 'Transaction', order: 'Order', promotion: 'Promotion', spam: 'Spam' }[category] || category;
}

/** "VM-HDFCBANK" → "HDFC Bank"-ish display name; falls back to thread name. */
export function senderName(message) {
  const thread = message.thread_name && message.thread_name.trim();
  if (thread && thread !== message.sender) return thread;
  const raw = String(message.sender || '').trim();
  const bare = raw.replace(/^(VM|AD|JD|AX|CP|TA|MM|BZ|BP)-/i, '');
  if (!bare) return raw || 'Unknown';
  if (/^\+?\d{5,}$/.test(bare)) return bare;
  return bare.length > 2 ? bare.charAt(0) + bare.slice(1).toLowerCase() : bare;
}

/* ---------------- toasts ---------------- */

let toastHost = null;

export function toast(message, kind = 'info', opts = {}) {
  if (!toastHost) toastHost = document.getElementById('toasts');
  if (!toastHost) return null;
  const node = h('div', { class: `toast toast-${kind}`, role: kind === 'err' ? 'alert' : 'status' });
  node.append(icon(kind === 'err' ? 'i-alert' : kind === 'ok' ? 'i-check-circle' : 'i-info'));
  node.append(h('span', { class: 'toast-msg', text: message }));
  let timer = 0;
  const close = () => {
    clearTimeout(timer);
    node.classList.add('is-leaving');
    node.addEventListener('animationend', () => node.remove(), { once: true });
    setTimeout(() => node.remove(), 400);
  };
  if (opts.action) {
    node.append(h('button', {
      type: 'button',
      class: 'btn btn-sm btn-ghost',
      text: opts.action.label,
      onclick: () => {
        opts.action.onClick();
        close();
      },
    }));
  }
  node.append(iconBtn('i-close', 'Dismiss message', close, { class: 'toast-close' }));
  toastHost.append(node);
  const ttl = opts.ttl ?? (kind === 'err' ? 7000 : 3400);
  if (ttl > 0) timer = setTimeout(close, ttl);
  return { close, node };
}

export const toastError = (err, fallback = 'Something went wrong.') => {
  const message = typeof err === 'string' ? err : err?.message || fallback;
  return toast(message, 'err');
};

/* ---------------- loading / empty ---------------- */

export function skeletonRows(count = 8) {
  const frag = document.createDocumentFragment();
  for (let i = 0; i < count; i += 1) {
    const row = h('div', { class: 'sk-row', 'aria-hidden': 'true' });
    row.append(h('div', { class: 'sk sk-circle' }));
    const stack = h('div', { class: 'sk-stack' });
    stack.append(
      h('div', { class: 'sk sk-line', style: { width: `${34 + ((i * 13) % 26)}%` } }),
      h('div', { class: 'sk sk-line sk-w-90', style: { height: '9px' } }),
      h('div', { class: 'sk sk-line', style: { width: `${22 + ((i * 9) % 20)}%`, height: '8px' } }),
    );
    row.append(stack);
    frag.append(row);
  }
  const wrap = h('div', {});
  wrap.append(frag);
  return wrap;
}

export function skeletonCard(height = 120) {
  return h('div', { class: 'card', style: { height: `${height}px`, padding: '16px' }, 'aria-hidden': 'true' },
    h('div', { class: 'sk sk-line sk-w-60', style: { height: '12px', marginBottom: '12px' } }),
    h('div', { class: 'sk sk-line sk-w-90', style: { height: '10px', marginBottom: '8px' } }),
    h('div', { class: 'sk sk-line sk-w-40', style: { height: '10px' } }),
  );
}

export function emptyState({ iconName = 'i-inbox', title, text, actions = [], brand = false, className = '' }) {
  const box = h('div', { class: `empty${className ? ` ${className}` : ''}` });
  const art = h('div', { class: 'empty-art', 'aria-hidden': 'true' });
  if (brand) {
    const mark = h('span', { class: 'brand-mark' });
    mark.append(h('span'), h('span'), h('span'), h('span'));
    art.append(mark);
  } else {
    art.append(icon(iconName));
  }
  box.append(art, h('p', { class: 'empty-title', text: title }));
  if (text) box.append(h('p', { class: 'empty-text', text }));
  if (actions.length) {
    const row = h('div', { class: 'empty-actions' });
    for (const action of actions) {
      row.append(h(action.href ? 'a' : 'button', {
        class: `btn ${action.primary ? 'btn-primary' : ''}`,
        href: action.href,
        type: action.href ? null : 'button',
        text: action.label,
        onclick: action.onClick,
      }));
    }
    box.append(row);
  }
  return box;
}

/* ---------------- dialogs / popovers ---------------- */

export function openDialog({ title, body, actions = [], width }) {
  const dialog = h('dialog', { class: 'dialog' });
  if (width) dialog.style.width = width;
  const head = h('div', { class: 'dialog-head' });
  head.append(h('h2', { text: title }), iconBtn('i-close', 'Close dialog', () => dialog.close()));
  const bodyNode = h('div', { class: 'dialog-body' });
  bodyNode.append(body);
  dialog.append(head, bodyNode);
  if (actions.length) {
    const foot = h('div', { class: 'dialog-foot' });
    for (const action of actions) {
      foot.append(h('button', {
        type: 'button',
        class: `btn ${action.primary ? 'btn-primary' : ''} ${action.danger ? 'btn-danger' : ''}`,
        text: action.label,
        onclick: async () => {
          const keep = action.onClick ? await action.onClick(dialog) : false;
          if (!keep) dialog.close();
        },
      }));
    }
    dialog.append(foot);
  }
  document.body.append(dialog);
  dialog.addEventListener('close', () => dialog.remove());
  dialog.showModal();
  const focusable = dialog.querySelector('input, textarea, select, button.btn-primary');
  if (focusable) focusable.focus();
  return dialog;
}

export function confirmDialog({ title, text, confirmLabel = 'Confirm', danger = false, requireText = null }) {
  return new Promise((resolve) => {
    let settled = false;
    const body = h('p', { class: 'hint', text });
    let input = null;
    if (requireText) {
      input = h('input', { class: 'input', type: 'text', placeholder: requireText, 'aria-label': `Type ${requireText} to confirm` });
      body.append(h('br'), h('br'), h('label', { class: 'field-label', text: `Type ${requireText} to confirm` }), input);
    }
    const dialog = openDialog({
      title,
      body,
      actions: [
        { label: 'Cancel', onClick: () => { settled = true; resolve(false); } },
        {
          label: confirmLabel,
          primary: !danger,
          danger,
          onClick: () => {
            if (requireText && input.value.trim() !== requireText) {
              input.focus();
              input.style.borderColor = 'var(--danger)';
              toast(`Type ${requireText} exactly to confirm.`, 'err');
              return true;
            }
            settled = true;
            resolve(true);
          },
        },
      ],
    });
    dialog.addEventListener('close', () => {
      if (!settled) resolve(false);
    });
  });
}

/** Position a floating element next to an anchor, clamped to the viewport. */
export function placePopover(el, anchor, opts = {}) {
  document.body.append(el);
  const margin = 10;
  const rect = anchor.getBoundingClientRect();
  const box = el.getBoundingClientRect();
  let top = rect.bottom + 8;
  if (top + box.height > window.innerHeight - margin) {
    top = Math.max(margin, rect.top - box.height - 8);
  }
  let left = opts.align === 'right' ? rect.right - box.width : rect.left;
  left = Math.min(Math.max(margin, left), window.innerWidth - box.width - margin);
  el.style.top = `${Math.round(top + window.scrollY)}px`;
  el.style.left = `${Math.round(left + window.scrollX)}px`;
}

export function closePopovers(except) {
  for (const node of document.querySelectorAll('.popover')) {
    if (except && node === except) continue;
    node.remove();
  }
}

export function popover({ title, content, anchor, align = 'left', headerExtra }) {
  closePopovers();
  const pop = h('div', { class: 'popover', role: 'dialog', 'aria-label': title });
  const head = h('div', { class: 'pop-head' });
  head.append(h('h3', { text: title }));
  if (headerExtra) head.append(headerExtra);
  head.append(iconBtn('i-close', 'Close', () => pop.remove()));
  pop.append(head);
  const body = h('div', { class: 'pop-body' });
  body.append(content);
  pop.append(body);
  placePopover(pop, anchor, { align });
  const onDocClick = (event) => {
    if (!pop.contains(event.target) && !anchor.contains(event.target)) {
      pop.remove();
      document.removeEventListener('click', onDocClick, true);
    }
  };
  setTimeout(() => document.addEventListener('click', onDocClick, true), 0);
  const onKey = (event) => {
    if (event.key === 'Escape') {
      pop.remove();
      document.removeEventListener('keydown', onKey);
      anchor.focus();
    }
  };
  document.addEventListener('keydown', onKey);
  return pop;
}

/* ---------------- clipboard ---------------- */

export async function copyText(text, label = 'Copied') {
  const value = String(text ?? '');
  if (!value) return false;
  try {
    if (navigator.clipboard && window.isSecureContext !== false) {
      await navigator.clipboard.writeText(value);
    } else {
      const area = h('textarea', { style: { position: 'fixed', top: '-1000px', opacity: '0' } });
      area.value = value;
      document.body.append(area);
      area.select();
      document.execCommand('copy');
      area.remove();
    }
    toast(`${label}: ${value}`, 'ok', { ttl: 2200 });
    return true;
  } catch {
    toast('Could not copy — select the text and copy manually.', 'err');
    return false;
  }
}

/* ---------------- selection / scroll dodging ---------------- */

export function scrollIntoViewIfNeeded(el, container) {
  if (!el || !container) return;
  const box = el.getBoundingClientRect();
  const view = container.getBoundingClientRect();
  if (box.top < view.top) container.scrollTop += box.top - view.top - 8;
  else if (box.bottom > view.bottom) container.scrollTop += box.bottom - view.bottom + 8;
}

/** Highlight OTP-like tokens inside a message body, returning safe HTML. */
export function highlightBody(body, opts = {}) {
  const text = String(body ?? '');
  const escaped = escapeHtml(text);
  const pattern = /\b(\d{4,8})\b/g;
  return escaped.replace(pattern, (match, digits) => {
    const isYear = /^(19|20)\d{2}$/.test(digits);
    const looksLikeOtp = opts.code && String(opts.code) === digits;
    if (isYear && !looksLikeOtp) return match;
    if (looksLikeOtp || (digits.length <= 6 && /otp|code|verif/i.test(text))) {
      return `<span class="bubble-otp">${digits}</span>`;
    }
    return match;
  });
}
