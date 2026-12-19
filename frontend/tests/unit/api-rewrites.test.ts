import { describe, expect, it } from 'vitest';
// @ts-expect-error Next's bundled path-to-regexp ships no type declarations.
import { match } from 'next/dist/compiled/path-to-regexp';
import { buildApiRewrites } from '../../api-rewrites.mjs';

const UUID = '75079d3a-4ffb-4ffb-9340-8f74cdfe73bf';

/** First rewrite that matches, in order, like Next.js does. */
function resolve(pathname: string, backendUrl = 'http://backend:8000'): string | null {
  for (const rewrite of buildApiRewrites(backendUrl)) {
    const result = match(rewrite.source, { decode: decodeURIComponent })(pathname);
    if (!result) continue;
    return rewrite.destination.replace(/:(\w+)\*?/g, (whole, name: string) => {
      const value = (result.params as Record<string, string | string[] | undefined>)[name];
      if (value === undefined) return whole;
      return Array.isArray(value) ? value.join('/') : value;
    });
  }
  return null;
}

describe('buildApiRewrites', () => {
  it('has no catch-all entry', () => {
    for (const { source } of buildApiRewrites('http://backend:8000')) {
      expect(source).not.toBe('/api/:path*');
      expect(source).not.toMatch(/^\/api\/:\w+\*$/);
    }
  });

  it('lists exactly the allowlisted sources, in order', () => {
    expect(buildApiRewrites('http://backend:8000').map((r) => r.source)).toEqual([
      '/api/auth/:path*',
      expect.stringMatching(/^\/api\/jobs\/:id\(/),
      '/api/maintenance',
    ]);
  });

  it('keeps /api/auth/* on NextAuth through the identity rewrite', () => {
    expect(resolve('/api/auth/session')).toBe('/api/auth/session');
    expect(resolve('/api/auth/callback/github')).toBe('/api/auth/callback/github');
  });

  it('proxies job detail by UUID and the maintenance status', () => {
    expect(resolve(`/api/jobs/${UUID}`)).toBe(`http://backend:8000/jobs/${UUID}`);
    expect(resolve('/api/maintenance')).toBe('http://backend:8000/maintenance');
  });

  it('falls back to localhost when BACKEND_URL is unset', () => {
    expect(resolve('/api/maintenance', '')).toBe('http://localhost:8000/maintenance');
  });

  it.each([
    '/api/admin/users',
    '/api/admin/maintenance',
    '/api/internal/bench/job-detail-counters',
    '/api/docs',
    '/api/openapi.json',
    '/api/redoc',
    '/api/ready',
    '/api/health',
    '/api/me',
    '/api/users/me',
    '/api/jobs',
    '/api/jobs/filters/companies',
    '/api/jobs/sitemap-ids',
    '/api/jobs/not-a-uuid',
    `/api/jobs/${UUID}/click`,
    `/api/jobs/${UUID}/related`,
    '/api/maintenance/extra',
    '/api/match/abc',
  ])('does not proxy %s', (pathname) => {
    expect(resolve(pathname)).toBeNull();
  });
});
