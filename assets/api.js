/* api.js — thin fetch layer over the SMSGrid JSON API.
   Every failure becomes an ApiError with a human message so views can toast,
   never a silently blank pane. */

export class ApiError extends Error {
  constructor(message, status = 0, detail = '') {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail || message;
  }
}

const BASE = '/api';
const DEFAULT_TIMEOUT = 15000;

function friendly(status, detail, path) {
  if (status === 404) return detail || 'Not found.';
  if (status === 409) return detail || 'That already exists.';
  if (status === 422) return detail || 'That input was not accepted.';
  if (status >= 500) return 'The SMSGrid service hit an error. Check its terminal output.';
  return detail || `Request failed (${status}) for ${path}.`;
}

export async function api(path, opts = {}) {
  const { method = 'GET', body, signal, timeout = DEFAULT_TIMEOUT, raw = false } = opts;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(new DOMException('timeout', 'TimeoutError')), timeout);
  const onAbort = () => controller.abort(signal.reason);
  if (signal) {
    if (signal.aborted) controller.abort(signal.reason);
    else signal.addEventListener('abort', onAbort, { once: true });
  }

  const init = { method, signal: controller.signal, headers: { Accept: 'application/json' } };
  if (body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(body);
  }

  try {
    const res = await fetch(BASE + path, init);
    if (raw) {
      if (!res.ok) throw new ApiError(friendly(res.status, '', path), res.status);
      return res;
    }
    const text = await res.text();
    let data = null;
    if (text) {
      try {
        data = JSON.parse(text);
      } catch {
        if (!res.ok) throw new ApiError('The service returned an unreadable response.', res.status);
        throw new ApiError('The service returned unreadable JSON.', 0);
      }
    }
    if (!res.ok) {
      const detail = data && typeof data.detail === 'string' ? data.detail : '';
      throw new ApiError(friendly(res.status, detail, path), res.status, detail);
    }
    return data;
  } catch (err) {
    if (err instanceof ApiError) throw err;
    if (err.name === 'AbortError' || err.name === 'TimeoutError') {
      if (signal && signal.aborted) throw err; // navigation cancelled: stay quiet
      throw new ApiError('The service did not respond. Is it still running?', 0);
    }
    throw new ApiError('Cannot reach the SMSGrid service.', 0);
  } finally {
    clearTimeout(timer);
    if (signal) signal.removeEventListener('abort', onAbort);
  }
}

export const get = (path, opts = {}) => api(path, { ...opts, method: 'GET' });
export const post = (path, body, opts = {}) => api(path, { ...opts, method: 'POST', body: body ?? {} });
export const patch = (path, body, opts = {}) => api(path, { ...opts, method: 'PATCH', body: body ?? {} });
export const del = (path, opts = {}) => api(path, { ...opts, method: 'DELETE' });
export const put = (path, body, opts = {}) => api(path, { ...opts, method: 'PUT', body: body ?? {} });

/** Probe /api/health. Never throws: returns {ok, version, counts, error}. */
export async function checkHealth(timeout = 4500) {
  try {
    const data = await api('/health', { timeout });
    if (!data || data.ok !== true) {
      return { ok: false, error: 'The service answered but reported it is not ready.' };
    }
    return { ok: true, version: data.version, counts: data.counts || {} };
  } catch (err) {
    return { ok: false, error: err.message || 'Cannot reach the SMSGrid service.' };
  }
}

/** Build a query string from an object, skipping empty values. */
export function qs(params) {
  const out = new URLSearchParams();
  for (const [key, value] of Object.entries(params || {})) {
    if (value === undefined || value === null || value === '' || value === false) continue;
    out.set(key, String(value));
  }
  const s = out.toString();
  return s ? `?${s}` : '';
}
