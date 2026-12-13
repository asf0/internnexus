import { auth } from '@/auth';
import { NextResponse } from 'next/server';
import {
  adminSignInPath,
  getMaintenanceStatus,
  isMaintenanceExemptPath,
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

  // Maintenance mode: serve the maintenance page with a 503 so crawlers keep
  // the indexed pages. /admin stays reachable so it can be switched off.
  if (!isMaintenanceExemptPath(nextUrl.pathname)) {
    const maintenance = await getMaintenanceStatus();
    if (maintenance.enabled) {
      const response = NextResponse.rewrite(new URL('/maintenance', nextUrl.origin), {
        status: 503,
        request: { headers: requestHeaders },
      });
      response.headers.set('Retry-After', MAINTENANCE_RETRY_AFTER_SECONDS);
      return applySecurityHeaders(response, nonce);
    }
  }

  const response = NextResponse.next({
    request: { headers: requestHeaders },
  });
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
     * - api routes (handled separately)
     */
    '/((?!_next/static|_next/image|favicon.ico|public/|api/).*)',
  ],
};
