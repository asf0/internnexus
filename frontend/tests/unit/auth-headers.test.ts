import { describe, expect, it } from 'vitest';
// @ts-expect-error next.config.mjs is untyped JS.
import nextConfig from '../../next.config.mjs';
import { authRouteHeaders } from '../../auth-headers.mjs';

describe('NextAuth page headers', () => {
  it('forbids framing of /api/auth/*', () => {
    expect(authRouteHeaders).toHaveLength(1);
    const [rule] = authRouteHeaders;
    expect(rule.source).toBe('/api/auth/:path*');
    expect(Object.fromEntries(rule.headers.map((h) => [h.key, h.value]))).toEqual({
      'X-Frame-Options': 'DENY',
      'Content-Security-Policy': "frame-ancestors 'none'",
    });
  });

  it('is wired into next.config headers()', async () => {
    await expect(nextConfig.headers?.()).resolves.toEqual(authRouteHeaders);
  });
});
