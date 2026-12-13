import { auth } from '@/auth';
import { NextResponse, type NextRequest } from 'next/server';
import { readBackendToken } from '@/lib/backend-token';
import {
  adminSignInPath,
  getMaintenanceStatus,
  isAdminToken,
  isMaintenanceExemptPath,
  MAINTENANCE_PREVIEW_COOKIE,
  type MaintenanceStatus,
} from '@/lib/maintenance.server';

const isDev = process.env.NODE_ENV !== 'production';
const MAINTENANCE_RETRY_AFTER_SECONDS = '300';
const backendUrl = process.env.BACKEND_URL || 'http://localhost:8000';

function generateNonce(): string {
  const bytes = new Uint8Array(16);
  crypto.getRandomValues(bytes);
  return btoa(String.fromCodePoint(...bytes));
}

export function buildCsp(nonce: string): string {
  const scriptSrc = [
    "'self'",
    `'nonce-${nonce}'`,
    'https://pagead2.googlesyndication.com',
    'https://googleads.g.doubleclick.net',
  ];
  if (isDev) {
    scriptSrc.push("'unsafe-eval'");
  }

  // Browser code only talks to this origin (backend calls go through the
  // relative /api rewrite), so no cross-origin connect targets are needed.
  const connectSrc = ["'self'"];
  if (isDev) {
    connectSrc.push(backendUrl);
  }

  return [
    "default-src 'self'",
    `script-src ${scriptSrc.join(' ')}`,
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: https:",
    "font-src 'self'",
    `connect-src ${connectSrc.join(' ')}`,
    "frame-ancestors 'none'",
    "base-uri 'self'",
    "object-src 'none'",
  ].join('; ');
}

function applySecurityHeaders(response: NextResponse, nonce: string): NextResponse {
  response.headers.set('X-Frame-Options', 'DENY');
  response.headers.set('X-Content-Type-Options', 'nosniff');
  response.headers.set('Referrer-Policy', 'strict-origin-when-cross-origin');
  response.headers.set('Permissions-Policy', 'camera=(), microphone=(), geolocation=()');
  response.headers.set('Content-Security-Policy', buildCsp(nonce));

  if (!isDev) {
    response.headers.set('Strict-Transport-Security', 'max-age=31536000; includeSubDomains');
  }

  return response;
}

const DEFAULT_MAINTENANCE_MESSAGE =
  'InternNexus is undergoing maintenance. Please try again shortly.';

/** Signed in, and the backend confirms the session belongs to an admin. */
async function requestIsFromAdmin(req: NextRequest, isLoggedIn: boolean): Promise<boolean> {
  const authSecret = process.env.AUTH_SECRET;
  if (!isLoggedIn || !authSecret) return false;
  const token = await readBackendToken((name) => req.cookies.get(name)?.value, authSecret);
  return token.ok && (await isAdminToken(token.token));
}

function maintenanceResponse(
  isApi: boolean,
  maintenance: MaintenanceStatus,
  origin: string,
  requestHeaders: Headers,
  nonce: string
): NextResponse {
  if (isApi) {
    const response = NextResponse.json(
      {
        detail: {
          error: 'MAINTENANCE',
          message: maintenance.message || DEFAULT_MAINTENANCE_MESSAGE,
        },
      },
      { status: 503 }
    );
    response.headers.set('Retry-After', MAINTENANCE_RETRY_AFTER_SECONDS);
    return response;
  }
  const response = NextResponse.rewrite(new URL('/maintenance', origin), {
    status: 503,
    request: { headers: requestHeaders },
  });
  response.headers.set('Retry-After', MAINTENANCE_RETRY_AFTER_SECONDS);
  return applySecurityHeaders(response, nonce);
}

/**
 * Auth-based middleware for admin route protection.
 * This runs via next-auth's auth wrapper.
 */
export const middleware = auth(async (req) => {
  const { nextUrl } = req;
  const isLoggedIn = !!req.auth;
  const nonce = generateNonce();
  const requestHeaders = new Headers(req.headers);
  requestHeaders.set('x-nonce', nonce);

  // Protect /admin/* routes
  if (nextUrl.pathname.startsWith('/admin')) {
    if (!isLoggedIn) {
      const callbackPath = `${nextUrl.pathname}${nextUrl.search}`;
      // The usual sign-in modal lives on the home page, which maintenance mode
      // replaces; NextAuth's built-in page (outside this matcher) still works.
      const maintenance = await getMaintenanceStatus();
      if (maintenance.enabled) {
        return applySecurityHeaders(
          NextResponse.redirect(new URL(adminSignInPath(callbackPath), nextUrl.origin)),
          nonce
        );
      }
      const loginUrl = new URL('/', nextUrl.origin);
      loginUrl.searchParams.set('auth', 'required');
      loginUrl.searchParams.set('callbackUrl', callbackPath);
      return applySecurityHeaders(NextResponse.redirect(loginUrl), nonce);
    }
  }

  // Maintenance mode: everyone but admins gets the maintenance page (503, so
  // crawlers keep the indexed pages) or a 503 JSON body on /api. /admin is
  // exempt so maintenance can always be switched off.
  const isApi = nextUrl.pathname.startsWith('/api/');
  let maintenanceChecked = false;
  let adminPreview = false;
  if (!isMaintenanceExemptPath(nextUrl.pathname)) {
    maintenanceChecked = true;
    const maintenance = await getMaintenanceStatus();
    if (maintenance.enabled) {
      if (!(await requestIsFromAdmin(req, isLoggedIn))) {
        return maintenanceResponse(isApi, maintenance, nextUrl.origin, requestHeaders, nonce);
      }
      adminPreview = true;
    }
  }

  if (isApi) {
    // Backend responses keep their own headers; only stop caches from keeping
    // what an admin fetched during maintenance.
    const response = NextResponse.next();
    if (adminPreview) response.headers.set('Cache-Control', 'private, no-store');
    return response;
  }

  const response = NextResponse.next({
    request: { headers: requestHeaders },
  });
  if (adminPreview) {
    // Never let a shared cache store the admin's view of the closed site.
    response.headers.set('Cache-Control', 'private, no-store');
    // Read client-side to show the "only admins can see this" banner.
    response.cookies.set(MAINTENANCE_PREVIEW_COOKIE, '1', {
      path: '/',
      sameSite: 'lax',
      secure: !isDev,
      maxAge: 300,
    });
  } else if (maintenanceChecked && req.cookies.has(MAINTENANCE_PREVIEW_COOKIE)) {
    response.cookies.delete(MAINTENANCE_PREVIEW_COOKIE);
  }
  return applySecurityHeaders(response, nonce);
});

export const proxy = middleware;

export const config = {
  matcher: [
    /*
     * Match all request paths except:
     * - _next/static (static files)
     * - _next/image (image optimization files)
     * - favicon.ico (favicon file)
     * - public folder files
     * - NextAuth (/api/auth, /api/auth/*), the frontend health check
     *   (/api/health) and internal routes (/api/internal/*): they must keep
     *   working during maintenance. Anchored to whole segments so a future
     *   /api/authors or /api/internal-x is still gated. The rest of /api is
     *   gated here.
     */
    '/((?!_next/static|_next/image|favicon.ico|public/|api/auth(?:/|$)|api/health$|api/internal/).*)',
  ],
};
