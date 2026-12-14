// No `import 'server-only'`: auth.ts imports this, and auth.ts is bundled
// into proxy.ts too. `next/headers` already fails any client-side import.
import { isIP } from 'node:net';
import { headers } from 'next/headers';

/**
 * Headers that let the backend attribute a server-side call to the visitor
 * instead of this container (rate limits, click ip_hash, user agent).
 *
 * Only `CF-Connecting-IP` is used. Cloudflare sets it on every request and
 * overwrites any client-supplied value, and in production the frontend is
 * reachable only through the Cloudflare tunnel (no published ports), so the
 * value cannot be forged by a visitor. `X-Forwarded-For` is deliberately
 * ignored: its leftmost entries are client-controlled. Outside Cloudflare
 * (local dev) the header is absent and nothing is forwarded, so the backend
 * falls back to the connecting address. The backend honours the header only
 * from TRUSTED_PROXY_IPS sources, which covers this container.
 *
 * Caveat: other containers on the `edge`/`default` Docker networks can reach
 * the frontend directly and set the header. The trust therefore rests on
 * those networks holding only our own services; the blast radius is limited
 * to the click `ip_hash`, per-IP rate-limit buckets and the login
 * brute-force bucket.
 *
 * Call it only from request-scoped, uncached fetches: `headers()` makes the
 * caller dynamic, and the forwarded values would split a Data Cache entry per
 * visitor.
 */
export async function getClientForwardHeaders(): Promise<Record<string, string>> {
  return forwardHeadersFrom(await headers());
}

/** The same selection, from a request's headers already in hand. */
export function forwardHeadersFrom(incoming: Headers): Record<string, string> {
  const out: Record<string, string> = {};
  const ip = incoming.get('cf-connecting-ip')?.trim();
  if (ip && isIP(ip) !== 0) out['CF-Connecting-IP'] = ip;
  const userAgent = incoming.get('user-agent')?.trim();
  if (userAgent) out['User-Agent'] = userAgent.slice(0, 500);
  return out;
}
