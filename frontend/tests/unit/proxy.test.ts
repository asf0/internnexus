import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { NextRequest } from 'next/server';

vi.mock('@/auth', () => ({ auth: (handler: unknown) => handler }));

const getMaintenanceStatus = vi.fn();
const isAdminToken = vi.fn();
vi.mock('@/lib/maintenance.server', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/maintenance.server')>();
  return {
    ...actual,
    getMaintenanceStatus: () => getMaintenanceStatus(),
    isAdminToken: (token: string) => isAdminToken(token),
  };
});

const readBackendToken = vi.fn();
vi.mock('@/lib/backend-token', () => ({
  readBackendToken: (...args: unknown[]) => readBackendToken(...args),
}));

import { unstable_doesMiddlewareMatch } from 'next/experimental/testing/server';
import { buildCsp, config, middleware } from '@/proxy';

type Handler = (req: unknown) => Promise<Response>;

function request(
  pathname: string,
  loggedIn = false,
  cookies: Record<string, string> = {},
  headersInit?: HeadersInit,
  method = 'GET'
) {
  const url = new URL(pathname, 'https://internnexus.test');
  return {
    method,
    nextUrl: url,
    url: url.toString(),
    headers: new Headers(headersInit),
    auth: loggedIn ? { user: { id: 'u1' } } : null,
    cookies: {
      get: (name: string) => (name in cookies ? { name, value: cookies[name] } : undefined),
      has: (name: string) => name in cookies,
    },
  } as unknown as NextRequest;
}

const run = (
  pathname: string,
  loggedIn = false,
  cookies: Record<string, string> = {},
  headersInit?: HeadersInit,
  method = 'GET'
) => (middleware as unknown as Handler)(request(pathname, loggedIn, cookies, headersInit, method));

beforeEach(() => {
  vi.stubEnv('AUTH_SECRET', 'test-auth-secret-that-is-at-least-32-chars');
  readBackendToken.mockReset();
  isAdminToken.mockReset();
  readBackendToken.mockResolvedValue({ ok: true, token: 'backend-token' });
  isAdminToken.mockResolvedValue(false);
});

describe('proxy CSP', () => {
  it('binds scripts to the per-request nonce', () => {
    const csp = buildCsp('nonce-value');
    expect(csp).toContain("script-src 'self' 'nonce-nonce-value'");
    expect(csp).toContain("frame-ancestors 'none'");
    expect(csp).not.toContain("script-src 'self' 'unsafe-inline'");
  });

  it('allows no third-party script, frame or connection origins', () => {
    const csp = buildCsp('n');
    expect(csp).toContain("default-src 'self'");
    expect(csp).toMatch(/script-src 'self' 'nonce-n'(?: 'unsafe-eval')?;/);
    expect(csp).toMatch(/connect-src 'self'(?: https?:\/\/\S+)?;/);
    expect(csp).not.toContain('frame-src');
    expect(csp).not.toMatch(/googlesyndication|doubleclick|adtrafficquality|fundingchoices/);
  });
});

describe('proxy maintenance gate', () => {
  beforeEach(() => {
    getMaintenanceStatus.mockReset();
  });

  it('serves a real 503 HTML page (no rewrite) when enabled', async () => {
    getMaintenanceStatus.mockResolvedValue({ enabled: true, message: 'Migrating' });
    const response = await run('/jobs');
    expect(response.status).toBe(503);
    expect(response.headers.get('Content-Type')).toContain('text/html');
    expect(response.headers.get('Retry-After')).toBe('300');
    expect(response.headers.get('Cache-Control')).toBe('no-store');
    expect(response.headers.get('x-middleware-rewrite')).toBeNull();
    expect(response.headers.get('Content-Security-Policy')).toBeTruthy();
    const html = await response.text();
    expect(html).toContain('Migrating');
    expect(html).toContain('/api/auth/signin');
    expect(html).toContain('Admin sign-in');
    expect(html.toLowerCase()).not.toContain('noindex');
    expect(html).not.toContain('<script');
  });

  it('escapes the admin-supplied message and keeps newlines', async () => {
    getMaintenanceStatus.mockResolvedValue({
      enabled: true,
      message: '<img src=x onerror=alert(1)> & "q"\nline two',
    });
    const html = await (await run('/jobs')).text();
    expect(html).not.toContain('<img');
    expect(html).toContain('&lt;img src=x onerror=alert(1)&gt; &amp; &quot;q&quot;\nline two');
    expect(html).toContain('white-space:pre-line');
  });

  it('falls back to a default message', async () => {
    getMaintenanceStatus.mockResolvedValue({ enabled: true, message: null });
    expect(await (await run('/jobs')).text()).toContain('scheduled maintenance');
  });

  it.each([
    '/robots.txt',
    '/sitemap.xml',
    '/sitemap-index.xml',
    '/sitemap/0.xml',
    '/llms.txt',
    '/og',
    '/manifest.webmanifest',
    '/sitemap/hubs.xml',
    '/icon/192',
    '/apple-icon',
  ])('keeps %s reachable during maintenance', async (path) => {
    getMaintenanceStatus.mockResolvedValue({ enabled: true, message: null });
    const response = await run(path);
    expect(response.status).toBe(200);
    expect(getMaintenanceStatus).not.toHaveBeenCalled();
  });

  it('still gates lookalike paths', async () => {
    getMaintenanceStatus.mockResolvedValue({ enabled: true, message: null });
    expect((await run('/iconography')).status).toBe(503);
  });

  it('passes through when disabled', async () => {
    getMaintenanceStatus.mockResolvedValue({ enabled: false, message: null });
    const response = await run('/jobs');
    expect(response.status).toBe(200);
    expect(response.headers.get('x-middleware-rewrite')).toBeNull();
  });

  it('keeps /admin reachable for signed-in admins without checking status', async () => {
    getMaintenanceStatus.mockResolvedValue({ enabled: true, message: null });
    const response = await run('/admin/maintenance', true);
    expect(response.status).toBe(200);
    expect(response.headers.get('x-middleware-rewrite')).toBeNull();
    expect(getMaintenanceStatus).not.toHaveBeenCalled();
  });

  it('does not loop on the maintenance page itself', async () => {
    getMaintenanceStatus.mockResolvedValue({ enabled: true, message: null });
    const response = await run('/maintenance');
    expect(response.status).toBe(200);
    expect(response.headers.get('x-middleware-rewrite')).toBeNull();
    expect(getMaintenanceStatus).not.toHaveBeenCalled();
  });
});

describe('proxy admin sign-in during maintenance', () => {
  beforeEach(() => {
    getMaintenanceStatus.mockReset();
  });

  it('sends signed-out admins to the NextAuth sign-in page instead of the gated home page', async () => {
    getMaintenanceStatus.mockResolvedValue({ enabled: true, message: null });
    const response = await run('/admin/maintenance');
    expect(response.status).toBe(307);
    const location = response.headers.get('location') ?? '';
    expect(location).toContain('/api/auth/signin');
    expect(decodeURIComponent(location)).toContain('callbackUrl=/admin/maintenance');
  });

  it('keeps the home-page sign-in redirect when maintenance is off', async () => {
    getMaintenanceStatus.mockResolvedValue({ enabled: false, message: null });
    const response = await run('/admin');
    expect(response.headers.get('location')).toContain('auth=required');
  });
});

describe('proxy admin preview during maintenance', () => {
  beforeEach(() => {
    getMaintenanceStatus.mockReset();
    getMaintenanceStatus.mockResolvedValue({ enabled: true, message: 'Migrating' });
  });

  it('lets a signed-in admin see the site, uncached, with the preview cookie', async () => {
    isAdminToken.mockResolvedValue(true);
    const response = await run('/jobs', true);
    expect(response.status).toBe(200);
    expect(response.headers.get('x-middleware-rewrite')).toBeNull();
    expect(response.headers.get('Cache-Control')).toBe('private, no-store');
    expect(response.headers.get('set-cookie')).toContain('inx_maintenance_preview=1');
    expect(isAdminToken).toHaveBeenCalledWith('backend-token');
  });

  it('still shows the maintenance page to signed-in non-admins', async () => {
    const response = await run('/jobs', true);
    expect(response.status).toBe(503);
    expect(await response.text()).toContain('Down for maintenance');
  });

  it('does not ask the backend about signed-out visitors', async () => {
    const response = await run('/jobs');
    expect(response.status).toBe(503);
    expect(isAdminToken).not.toHaveBeenCalled();
  });

  it('treats an unreadable session token as not an admin', async () => {
    readBackendToken.mockResolvedValue({ ok: false, reason: 'invalid' });
    const response = await run('/jobs', true);
    expect(response.status).toBe(503);
    expect(isAdminToken).not.toHaveBeenCalled();
  });

  it('answers /api with 503 JSON for non-admins', async () => {
    const response = await run('/api/jobs/123');
    expect(response.status).toBe(503);
    expect(response.headers.get('Retry-After')).toBe('300');
    await expect(response.json()).resolves.toEqual({
      detail: { error: 'MAINTENANCE', message: 'Migrating' },
    });
  });

  it('passes /api through for admins without page security headers', async () => {
    isAdminToken.mockResolvedValue(true);
    const response = await run('/api/jobs/123', true);
    expect(response.status).toBe(200);
    expect(response.headers.get('Cache-Control')).toBe('private, no-store');
    expect(response.headers.get('Content-Security-Policy')).toBeNull();
  });

  it('clears a leftover preview cookie once maintenance is off', async () => {
    getMaintenanceStatus.mockResolvedValue({ enabled: false, message: null });
    const response = await run('/jobs', true, { inx_maintenance_preview: '1' });
    expect(response.status).toBe(200);
    expect(response.headers.get('set-cookie')).toMatch(/inx_maintenance_preview=;/);
    expect(response.headers.get('Cache-Control')).toBeNull();
  });
});

describe('proxy matcher', () => {
  const matches = (url: string) => unstable_doesMiddlewareMatch({ config, url });

  it.each([
    '/api/auth',
    '/api/auth/session',
    '/api/auth/callback/google',
    '/api/health',
    '/api/internal/job-cache/revalidate',
  ])('leaves %s to its own handler', (url) => {
    expect(matches(url)).toBe(false);
  });

  it.each([
    '/',
    '/jobs/123',
    '/api/jobs/123',
    '/api/authors',
    '/api/healthz',
    '/api/internal-stats',
  ])('gates %s', (url) => {
    expect(matches(url)).toBe(true);
  });
});

describe('proxy edge cases', () => {
  beforeEach(() => {
    getMaintenanceStatus.mockReset();
  });

  it('leaves /api untouched when maintenance is off', async () => {
    getMaintenanceStatus.mockResolvedValue({ enabled: false, message: null });
    const response = await run('/api/jobs/123', true);
    expect(response.status).toBe(200);
    expect(response.headers.get('Content-Security-Policy')).toBeNull();
    expect(response.headers.get('Cache-Control')).toBeNull();
    expect(response.headers.get('set-cookie')).toBeNull();
    expect(response.headers.get('x-middleware-request-x-nonce')).toBeNull();
  });

  it('keeps /api/maintenance reachable while maintenance is on', async () => {
    getMaintenanceStatus.mockResolvedValue({ enabled: true, message: null });
    expect((await run('/api/maintenance')).status).toBe(200);
  });

  it('does not touch a leftover preview cookie inside /admin', async () => {
    getMaintenanceStatus.mockResolvedValue({ enabled: true, message: null });
    const response = await run('/admin/jobs', true, { inx_maintenance_preview: '1' });
    expect(response.status).toBe(200);
    expect(response.headers.get('set-cookie') ?? '').not.toContain('inx_maintenance_preview');
  });

  it('fails closed when AUTH_SECRET is missing', async () => {
    vi.stubEnv('AUTH_SECRET', '');
    getMaintenanceStatus.mockResolvedValue({ enabled: true, message: null });
    isAdminToken.mockResolvedValue(true);
    const response = await run('/jobs', true);
    expect(response.status).toBe(503);
    expect(readBackendToken).not.toHaveBeenCalled();
  });
});

describe('proxy markdown content negotiation', () => {
  beforeEach(() => {
    getMaintenanceStatus.mockReset();
    getMaintenanceStatus.mockResolvedValue({ enabled: false, message: null });
  });

  it('rewrites negotiable public paths to /md when Accept requests text/markdown', async () => {
    const home = await run('/', false, {}, { Accept: 'text/markdown' });
    expect(home.headers.get('x-middleware-rewrite')).toBe('https://internnexus.test/md');
    expect(home.headers.get('Vary')).toContain('Accept');

    const job = await run(
      '/jobs/592cd08b-1902-4518-8473-66f58d386052?ref=agent',
      false,
      {},
      { Accept: 'text/markdown, text/html;q=0.9' }
    );
    expect(job.headers.get('x-middleware-rewrite')).toBe(
      'https://internnexus.test/md/jobs/592cd08b-1902-4518-8473-66f58d386052?ref=agent'
    );
    expect(job.headers.get('Vary')).toContain('Accept');
  });

  it('serves HTML by default and emits Vary: Accept on negotiable routes', async () => {
    const response = await run(
      '/',
      false,
      {},
      { Accept: 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8' }
    );
    expect(response.headers.get('x-middleware-rewrite')).toBeNull();
    expect(response.headers.get('Vary')).toContain('Accept');
  });

  it('does not rewrite RSC requests, POST requests, or non-negotiable paths', async () => {
    const rsc = await run('/', false, {}, { Accept: 'text/markdown', rsc: '1' });
    expect(rsc.headers.get('x-middleware-rewrite')).toBeNull();

    const post = await run('/', false, {}, { Accept: 'text/markdown' }, 'POST');
    expect(post.headers.get('x-middleware-rewrite')).toBeNull();

    const robots = await run('/robots.txt', false, {}, { Accept: 'text/markdown' });
    expect(robots.headers.get('x-middleware-rewrite')).toBeNull();
  });

  it('still gates with 503 during maintenance even when Accept: text/markdown is sent', async () => {
    getMaintenanceStatus.mockResolvedValue({ enabled: true, message: 'Migrating' });
    const response = await run('/', false, {}, { Accept: 'text/markdown' });
    expect(response.status).toBe(503);
  });
});
