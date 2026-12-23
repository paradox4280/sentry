// Talking to Sentry, and the API key that this needs.

export const PATIENCE = 10000; // ms to wait for an answer
export const KEY = 'sentry-api-key';

export let key = localStorage.getItem(KEY) ?? sessionStorage.getItem(KEY);
let changing = null; // while Sentry makes a new key

export class RefusedKey extends Error {}
export class Failed extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

/** Is the key still here after the browser was closed? */
export function isRemembered() {
  return localStorage.getItem(KEY) !== null;
}

export function keepKey(value, remember) {
  key = value;
  (remember ? localStorage : sessionStorage).setItem(KEY, value);
  (remember ? sessionStorage : localStorage).removeItem(KEY);
}

export function forgetKey() {
  dropKey();
  localStorage.removeItem(KEY);
  sessionStorage.removeItem(KEY);
}

/** Stop using a refused key. Another tab may just be replacing it, so leave it stored. */
export function dropKey() {
  key = null;
}

/** Make a new API key, which signs out every other device. */
export async function changeKey() {
  const change = async () => {
    const answer = await call('/api/key', { method: 'POST' });
    keepKey(answer.key, isRemembered());
  };
  changing = change();
  try {
    await changing;
  } finally {
    changing = null;
  }
}

/** @param {{method?: string, body?: object, using?: string}} options using: another key */
export async function call(path, options = {}) {
  const { method = 'GET', body, using = key } = options;
  const headers = {};
  // Headers only carry bytes, so send the UTF-8 bytes of the key.
  if (using) {
    headers['X-API-Key'] = String.fromCharCode(...new TextEncoder().encode(using));
  }
  if (body) headers['Content-Type'] = 'application/json';

  const response = await fetch(path, {
    method,
    headers,
    body: body && JSON.stringify(body),
    cache: 'no-store',
    signal: AbortSignal.timeout(method === 'GET' ? PATIENCE : 2 * PATIENCE),
  });
  const answer = await response.json().catch(() => ({}));
  if (response.status === 401) {
    if (path !== '/api/key') await changing?.catch(() => {});
    // The key was replaced while this was on its way.
    if (key && options.using === undefined && key !== using) return call(path, options);
    throw new RefusedKey();
  }
  if (!response.ok) {
    const reason = typeof answer.detail === 'string' ? answer.detail : answer.err;
    throw new Failed(reason || `Sentry answered with error ${response.status}.`, response.status);
  }
  return answer;
}
