import { auth } from '@/auth';
import { NextResponse, type NextRequest } from 'next/server';
import { readBackendToken } from '@/lib/backend-token';
import { forwardHeadersFrom } from '@/lib/client-forward-headers';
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
    // AdSense loader and its helper scripts (Google's published AdSense CSP).
    'https://pagead2.googlesyndication.com',
    'https://googleads.g.doubleclick.net',
    // Ad creatives and ad-quality/anti-fraud scripts.
    'https://tpc.googlesyndication.com',
    'https://*.adtrafficquality.google',
    // Funding Choices consent message (EEA/UK).
    'https://fundingchoicesmessages.google.com',
    // Further loaders adsbygoogle.js pulls in for some ad formats. No
    // 'strict-dynamic' (Google's preferred AdSense CSP): it would require a
    // nonce on every script, and statically rendered pages (/about, ...) have
    // none. Note that ad hosts in script-src are a known CSP-bypass surface
    // if HTML injection ever lands; that is the price of running AdSense.
    'https://www.googletagservices.com',
    'https://partner.googleadservices.com',
    'https://adservice.google.com',
  ];
  if (isDev) {
    scriptSrc.push("'unsafe-eval'");
  }

  // Our own code only talks to this origin (backend calls go through the
  // relative /api rewrite).
  // The exception is AdSense, which reports and fetches from these origins.
  const connectSrc = [
    "'self'",
    'https://pagead2.googlesyndication.com',
    'https://*.adtrafficquality.google',
    'https://csi.gstatic.com',
    'https://fundingchoicesmessages.google.com',
  ];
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
    // Ad iframes: without this they fall back to default-src 'self' and break.
    // googleads.g.doubleclick.net / tpc.googlesyndication.com serve the ad
    // frames, www.google.com is used for ad-serving sub-frames.
    "frame-src 'self' https://googleads.g.doubleclick.net https://tpc.googlesyndication.com https://www.google.com https://*.adtrafficquality.google https://fundingchoicesmessages.google.com https://*.safeframe.googlesyndication.com",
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

const PAGE_MAINTENANCE_MESSAGE =
  'We are doing some scheduled maintenance and will be back shortly.';
const DEFAULT_MAINTENANCE_MESSAGE =
  'InternNexus is undergoing maintenance. Please try again shortly.';

/** Signed in, and the backend confirms the session belongs to an admin. */
async function requestIsFromAdmin(req: NextRequest, isLoggedIn: boolean): Promise<boolean> {
  const authSecret = process.env.AUTH_SECRET;
  if (!isLoggedIn || !authSecret) return false;
  const token = await readBackendToken((name) => req.cookies.get(name)?.value, authSecret);
  return token.ok && (await isAdminToken(token.token, forwardHeadersFrom(req.headers)));
}

function escapeHtml(text: string): string {
  return text
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#39;');
}

/**
 * Self-contained maintenance document. App Router pages cannot set a 503 and
 * Next drops the status of a rewrite in production, so the proxy serves this
 * directly. Deliberately no robots meta: crawlers ignore the body of a 503,
 * and a noindex would stick if the status were ever wrong. Inline style only
 * (CSP allows it); no scripts.
 */
function maintenanceHtml(message: string): string {
  return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Down for maintenance | InternNexus</title>
<style>
:root{color-scheme:light dark;--bg:#fff;--fg:#0f172a;--muted:#64748b;--secondary:#334155}
@media (prefers-color-scheme:dark){:root{--bg:#0b1120;--fg:#f1f5f9;--muted:#94a3b8;--secondary:#cbd5e1}}
body{margin:0;background:var(--bg);color:var(--fg);font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
main{min-height:100vh;box-sizing:border-box;display:flex;flex-direction:column;align-items:center;justify-content:center;padding:1.5rem;text-align:center}
.brand{margin:0 0 .5rem;color:var(--muted);font-size:.875rem;font-weight:600;letter-spacing:.05em;text-transform:uppercase}
h1{margin:0 0 .75rem;font-size:1.5rem;font-weight:700}
.msg{max-width:28rem;margin:0;color:var(--secondary);white-space:pre-line}
.note{margin:1.5rem 0 0;color:var(--muted);font-size:.875rem}
a{margin-top:2.5rem;color:var(--muted);font-size:.75rem;text-decoration:underline}
</style>
</head>
<body>
<main>
<p class="brand">InternNexus</p>
<h1>Down for maintenance</h1>
<p class="msg">${escapeHtml(message)}</p>
<p class="note">Please check back in a few minutes.</p>
<a href="${escapeHtml(adminSignInPath())}">Admin sign-in</a>
</main>
</body>
</html>
`;
}

function maintenanceResponse(
  isApi: boolean,
  maintenance: MaintenanceStatus,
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
  const response = new NextResponse(
    maintenanceHtml(maintenance.message || PAGE_MAINTENANCE_MESSAGE),
    {
      status: 503,
      headers: {
        'Content-Type': 'text/html; charset=utf-8',
        'Retry-After': MAINTENANCE_RETRY_AFTER_SECONDS,
        'Cache-Control': 'no-store',
      },
    }
  );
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
  if (nextUrl.pathname === '/admin' || nextUrl.pathname.startsWith('/admin/')) {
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

  // Maintenance mode: everyone but admins gets the maintenance page (served
  // directly with a real 503, so crawlers keep the indexed pages) or a 503 JSON body on /api. /admin is
  // exempt so maintenance can always be switched off.
  const isApi = nextUrl.pathname.startsWith('/api/');
  let maintenanceChecked = false;
  let adminPreview = false;
  if (!isMaintenanceExemptPath(nextUrl.pathname)) {
    maintenanceChecked = true;
    const maintenance = await getMaintenanceStatus();
    if (maintenance.enabled) {
      if (!(await requestIsFromAdmin(req, isLoggedIn))) {
        return maintenanceResponse(isApi, maintenance, nonce);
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
