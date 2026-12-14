// Talks to the server. Every change request carries X-Portal (the server's CSRF guard).
let onAuthLost = () => {};
export const setAuthLostHandler = (fn) => { onAuthLost = fn; };

export class ApiError extends Error {
  constructor(status, body) {
    super(body?.error || `Request failed (${status})`);
    this.status = status;
    this.body = body || {};
  }
}

export async function api(path, { method = 'GET', body, raw, headers = {}, quiet = false } = {}) {
  const opts = { method, headers: { ...headers }, credentials: 'same-origin', cache: 'no-store' };
  if (method !== 'GET') opts.headers['X-Portal'] = '1';
  if (raw !== undefined) {
    opts.body = raw;
  } else if (body !== undefined) {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(body);
  }
  let res;
  try {
    res = await fetch(path, opts);
  } catch {
    throw new ApiError(0, { error: "Can't reach the portal. Check that Tailscale is on and the laptop is awake." });
  }
  const isJson = (res.headers.get('content-type') || '').includes('application/json');
  const data = isJson ? await res.json().catch(() => ({})) : null;
  if (!res.ok) {
    const err = new ApiError(res.status, data || { error: res.statusText });
    if (res.status === 401 && !quiet && (err.body.locked || err.body.signedOut || err.body.stage)) onAuthLost(err.body);
    throw err;
  }
  return isJson ? data : res;
}

export const post = (path, body, o) => api(path, { method: 'POST', body: body ?? {}, ...o });
