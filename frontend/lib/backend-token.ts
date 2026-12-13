import { decode } from 'next-auth/jwt';

export type BackendTokenResult =
  | { readonly ok: true; readonly token: string }
  | { readonly ok: false; readonly reason: 'missing' | 'invalid' };

const SESSION_COOKIE_NAMES = [
  '__Secure-authjs.session-token',
  'authjs.session-token',
  'next-auth.session-token',
] as const;

// Auth.js splits a large session cookie into `<name>.0`, `<name>.1`, ... and
// joins them in order when reading. Cap the scan so a junk cookie set cannot
// make us loop for long.
const MAX_SESSION_CHUNKS = 32;

function readSessionCookie(
  getCookie: (name: string) => string | undefined,
  name: string
): string | undefined {
  const whole = getCookie(name);
  if (whole) return whole;
  const chunks: string[] = [];
  for (let i = 0; i < MAX_SESSION_CHUNKS; i++) {
    const chunk = getCookie(`${name}.${i}`);
    if (!chunk) break;
    chunks.push(chunk);
  }
  return chunks.length > 0 ? chunks.join('') : undefined;
}

/**
 * Pull the backend JWT out of the Auth.js session cookie (whole or chunked).
 * Takes a cookie getter so server components (next/headers) and the proxy
 * (request cookies) share one implementation. The token never leaves the server.
 */
export async function readBackendToken(
  getCookie: (name: string) => string | undefined,
  authSecret: string
): Promise<BackendTokenResult> {
  // A leftover cookie under one name (e.g. stale `__Secure-` chunks from an
  // earlier HTTPS run) must not shadow a valid session under another name.
  let sawCookie = false;
  for (const cookieName of SESSION_COOKIE_NAMES) {
    const value = readSessionCookie(getCookie, cookieName);
    if (!value) continue;
    sawCookie = true;
    try {
      const decoded = await decode({ token: value, secret: authSecret, salt: cookieName });
      if (typeof decoded?.backendToken === 'string' && decoded.backendToken) {
        return { ok: true, token: decoded.backendToken };
      }
    } catch {
      // Try the next candidate name.
    }
  }
  return { ok: false, reason: sawCookie ? 'invalid' : 'missing' };
}
