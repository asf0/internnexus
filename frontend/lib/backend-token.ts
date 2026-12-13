import { decode } from 'next-auth/jwt';

export type BackendTokenResult =
  | { readonly ok: true; readonly token: string }
  | { readonly ok: false; readonly reason: 'missing' | 'invalid' };

const SESSION_COOKIE_NAMES = [
  '__Secure-authjs.session-token',
  'authjs.session-token',
  'next-auth.session-token',
] as const;

/**
 * Pull the backend JWT out of the Auth.js session cookie. Takes a cookie
 * getter so server components (next/headers) and the proxy (request cookies)
 * share one implementation. The token never leaves the server.
 */
export async function readBackendToken(
  getCookie: (name: string) => string | undefined,
  authSecret: string
): Promise<BackendTokenResult> {
  const cookieName = SESSION_COOKIE_NAMES.find((name) => getCookie(name));
  if (!cookieName) {
    return { ok: false, reason: 'missing' };
  }

  try {
    const decoded = await decode({
      token: getCookie(cookieName),
      secret: authSecret,
      salt: cookieName,
    });
    return typeof decoded?.backendToken === 'string' && decoded.backendToken
      ? { ok: true, token: decoded.backendToken }
      : { ok: false, reason: 'invalid' };
  } catch {
    return { ok: false, reason: 'invalid' };
  }
}
