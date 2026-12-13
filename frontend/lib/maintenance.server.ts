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

const EXEMPT_PREFIXES = ['/admin', '/maintenance'];
// Metadata routes the maintenance page itself needs.
const EXEMPT_EXACT = new Set(['/icon', '/apple-icon', '/manifest.webmanifest']);

/** Paths that stay reachable while maintenance mode is on. */
export function isMaintenanceExemptPath(pathname: string): boolean {
  if (EXEMPT_EXACT.has(pathname)) return true;
  return EXEMPT_PREFIXES.some((prefix) => pathname === prefix || pathname.startsWith(`${prefix}/`));
}
