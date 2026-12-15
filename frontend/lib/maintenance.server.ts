import { BACKEND_URL } from './config';
import { MaintenanceStatusSchema } from './schemas';

export interface MaintenanceStatus {
  readonly enabled: boolean;
  readonly message: string | null;
}

/** Matches the backend's own status cache, so a toggle lands within ~10 s. */
const CACHE_TTL_MS = 5_000;
const FETCH_TIMEOUT_MS = 1_500;

export const MAINTENANCE_OFF: MaintenanceStatus = { enabled: false, message: null };

let cached: { readonly at: number; readonly status: MaintenanceStatus } | null = null;
let inFlight: Promise<MaintenanceStatus> | null = null;
// Bumped by resetMaintenanceCache so a fetch started before a reset cannot
// write its (possibly stale) result back into the cache.
let generation = 0;

async function fetchStatus(): Promise<MaintenanceStatus> {
  try {
    const response = await fetch(`${BACKEND_URL}/maintenance`, {
      cache: 'no-store',
      signal: AbortSignal.timeout(FETCH_TIMEOUT_MS),
    });
    if (!response.ok) return MAINTENANCE_OFF;
    const parsed = MaintenanceStatusSchema.safeParse(await response.json());
    if (!parsed.success) return MAINTENANCE_OFF;
    return { enabled: parsed.data.enabled, message: parsed.data.message ?? null };
  } catch {
    // Fail open: an unreachable status endpoint must never take the site down.
    return MAINTENANCE_OFF;
  }
}

/**
 * Public maintenance state, cached per process for a few seconds so the proxy
 * does not call the backend on every request. Concurrent misses share one fetch.
 */
export async function getMaintenanceStatus(): Promise<MaintenanceStatus> {
  const now = Date.now();
  if (cached && now - cached.at < CACHE_TTL_MS) return cached.status;
  if (!inFlight) {
    const startedGeneration = generation;
    const request = fetchStatus()
      .then((status) => {
        if (startedGeneration === generation) cached = { at: Date.now(), status };
        return status;
      })
      .finally(() => {
        if (inFlight === request) inFlight = null;
      });
    inFlight = request;
  }
  return inFlight;
}

/**
 * Drop this module instance's cached state (in tests, and after an admin
 * toggle). The proxy is bundled separately and keeps its own copy, which
 * catches up within the TTL.
 */
export function resetMaintenanceCache(): void {
  generation += 1;
  cached = null;
  inFlight = null;
}

/** NextAuth's built-in sign-in page: reachable while maintenance mode is on. */
export function adminSignInPath(callbackPath = '/admin/maintenance'): string {
  return `/api/auth/signin?callbackUrl=${encodeURIComponent(callbackPath)}`;
}

// /api/auth (NextAuth), /api/health and /api/internal are outside the proxy
// matcher, so they never reach this check.
//
// Prefixes match whole path segments only ("/icon" and "/icon/192", never
// "/iconography").
const EXEMPT_PREFIXES = [
  '/admin',
  '/maintenance',
  // Chunked sitemaps (/sitemap/0.xml, /sitemap/hubs.xml, ...).
  '/sitemap',
  // Generated icons (/icon, /icon/192, /apple-icon, ...), which the
  // maintenance page itself needs.
  '/icon',
  '/apple-icon',
];
// Crawler-facing files must keep answering during maintenance: a 5xx
// robots.txt makes Google stop crawling the whole site. Plus the OG image,
// the web manifest, and the backend's readiness and status endpoints so
// uptime checks keep working.
const EXEMPT_EXACT = new Set([
  '/robots.txt',
  '/sitemap-index.xml',
  '/og',
  '/manifest.webmanifest',
  // AdSense's crawler checks the authorized-sellers file.
  '/ads.txt',
  '/api/ready',
  '/api/maintenance',
]);

/** Paths that stay reachable while maintenance mode is on. */
export function isMaintenanceExemptPath(pathname: string): boolean {
  if (EXEMPT_EXACT.has(pathname)) return true;
  return EXEMPT_PREFIXES.some((prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`));
}

/** Non-HttpOnly marker cookie the proxy sets while an admin previews the site. */
export const MAINTENANCE_PREVIEW_COOKIE = 'inx_maintenance_preview';

const ADMIN_CHECK_TTL_MS = 60_000;
/** How long a known answer may stand in when the backend can't be asked. */
const ADMIN_CHECK_STALE_MS = 10 * 60_000;
const ADMIN_CHECK_MAX_ENTRIES = 200;
const adminChecks = new Map<string, { readonly at: number; readonly isAdmin: boolean }>();

/**
 * Whether a backend token belongs to an admin, via the backend's GET /admin/me.
 * Only consulted while maintenance mode is on. Answers are cached per token for
 * a minute.
 *
 * Pass the visitor's forwarding headers (`forwardHeadersFrom`): the backend
 * rate-limits per client IP, and without them every visitor's check shares
 * this container's one bucket, so a busy minute would lock admins out.
 *
 * When the backend can't answer (429, 5xx, network), the token's last answer
 * is reused for up to ten minutes after it was given; with none, the check
 * fails closed (not an admin). Failures are never cached. A 429 counts: with
 * the IP forwarded, only the visitor's own requests can exhaust the limit, so
 * the most a revoked admin gains is ten more minutes of the maintenance
 * preview of the public site.
 */
export async function isAdminToken(
  token: string,
  forwardHeaders: Readonly<Record<string, string>> = {}
): Promise<boolean> {
  const now = Date.now();
  const hit = adminChecks.get(token);
  if (hit && now - hit.at < ADMIN_CHECK_TTL_MS) return hit.isAdmin;
  const fallback = hit && now - hit.at < ADMIN_CHECK_STALE_MS ? hit.isAdmin : false;

  let isAdmin: boolean;
  try {
    // Headers, not an object spread: set() replaces any forwarded
    // authorization whatever its case, so only the visitor's token is sent.
    const headers = new Headers(forwardHeaders);
    headers.set('Authorization', `Bearer ${token}`);
    const response = await fetch(`${BACKEND_URL}/admin/me`, {
      cache: 'no-store',
      headers,
      signal: AbortSignal.timeout(FETCH_TIMEOUT_MS),
    });
    if (response.ok) {
      isAdmin = true;
    } else if (response.status === 401 || response.status === 403) {
      isAdmin = false;
    } else {
      return fallback;
    }
  } catch {
    return fallback;
  }

  adminChecks.delete(token);
  if (adminChecks.size >= ADMIN_CHECK_MAX_ENTRIES) {
    // Map keeps insertion order: drop the oldest entry.
    const oldest = adminChecks.keys().next().value;
    if (oldest !== undefined) adminChecks.delete(oldest);
  }
  adminChecks.set(token, { at: now, isAdmin });
  return isAdmin;
}

/** Test helper. */
export function resetAdminCheckCache(): void {
  adminChecks.clear();
}
