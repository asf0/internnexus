// Security headers for NextAuth's own pages (/api/auth/signin, /signout, ...).
//
// proxy.ts, which sets the site-wide CSP and friends, excludes /api/auth from
// its matcher, so these pages would otherwise be frameable (clickjacking of
// the sign-in form). Only frame-ancestors is set: NextAuth's built-in pages
// use inline styles and scripts that a fuller CSP would break.
export const authRouteHeaders = [
  {
    source: '/api/auth/:path*',
    headers: [
      { key: 'X-Frame-Options', value: 'DENY' },
      { key: 'Content-Security-Policy', value: "frame-ancestors 'none'" },
    ],
  },
];
