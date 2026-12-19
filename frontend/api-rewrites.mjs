// Rewrites from the public /api/* namespace to the backend.
//
// This is an allowlist. The backend has admin, internal and docs routes
// (/admin/*, /internal/*, /docs, /openapi.json) that must never be reachable
// from the internet, so there is deliberately no catch-all: any /api/... path
// that is not a Next route handler (app/api/**) or listed here ends in a 404
// from Next.
//
// Every entry exists because the browser calls it:
//   /api/jobs/:id      components/jobs/fetchJobDetail.ts
//   /api/maintenance   components/common/MaintenancePreviewBanner.tsx
// Add a path here only together with the client code that needs it.

const UUID = '[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}';

/**
 * @param {string | undefined} backendUrl
 * @returns {{ source: string, destination: string }[]}
 */
export function buildApiRewrites(backendUrl) {
  const backend =
    typeof backendUrl === 'string' && backendUrl.length > 0 ? backendUrl : 'http://localhost:8000';
  return [
    // Next.js matches rewrites in order and stops at the first hit. This
    // identity rewrite keeps /api/auth/* on NextAuth's own route handler
    // (app/api/auth/[...nextauth]/route.ts) even if a proxied entry below
    // is ever widened.
    {
      source: '/api/auth/:path*',
      destination: '/api/auth/:path*',
    },
    // Job detail by UUID only: /api/jobs/filters/*, /api/jobs/sitemap-ids and
    // /api/jobs/:id/click are not part of the browser's needs.
    {
      source: `/api/jobs/:id(${UUID})`,
      destination: `${backend}/jobs/:id`,
    },
    {
      source: '/api/maintenance',
      destination: `${backend}/maintenance`,
    },
  ];
}
