/**
 * The backend can reject a token the Auth.js session still holds (revoked DB
 * session, deleted account, logout elsewhere). Auth.js cannot know, so callers
 * that see a backend 401 for a signed-in user send the browser through this
 * route, which clears the Auth.js cookie and returns to `next`.
 */
export const SESSION_EXPIRED_PATH = '/api/auth/expired';

/** Only same-site relative paths are allowed as a return target. */
export function safeReturnPath(next: string | null | undefined): string {
  if (!next || !next.startsWith('/') || next.startsWith('//') || next.includes('\\')) return '/';
  // The URL parser strips tabs/newlines, so "/\t/host" would become "//host".
  for (const ch of next) if (ch.charCodeAt(0) < 0x20 || ch === '\x7f') return '/';
  return next;
}

export function sessionExpiredUrl(next = '/'): string {
  return `${SESSION_EXPIRED_PATH}?next=${encodeURIComponent(safeReturnPath(next))}`;
}
