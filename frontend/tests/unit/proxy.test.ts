import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { NextRequest } from 'next/server';

vi.mock('@/auth', () => ({ auth: (handler: unknown) => handler }));

const getMaintenanceStatus = vi.fn();
vi.mock('@/lib/maintenance.server', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@/lib/maintenance.server')>();
  return { ...actual, getMaintenanceStatus: () => getMaintenanceStatus() };
});

import { buildCsp, middleware } from '@/proxy';

type Handler = (req: unknown) => Promise<Response>;

function request(pathname: string, loggedIn = false) {
  const url = new URL(pathname, 'https://internnexus.test');
  return {
    nextUrl: url,
    url: url.toString(),
    headers: new Headers(),
    auth: loggedIn ? { user: { id: 'u1' } } : null,
  } as unknown as NextRequest;
}

const run = (pathname: string, loggedIn = false) =>
  (middleware as unknown as Handler)(request(pathname, loggedIn));

describe('proxy CSP', () => {
  it('binds scripts to the per-request nonce', () => {
    const csp = buildCsp('nonce-value');
    expect(csp).toContain("script-src 'self' 'nonce-nonce-value'");
    expect(csp).toContain("frame-ancestors 'none'");
    expect(csp).not.toContain("script-src 'self' 'unsafe-inline'");
  });
});

describe('proxy maintenance gate', () => {
  beforeEach(() => {
    getMaintenanceStatus.mockReset();
  });

  it('rewrites public pages to /maintenance with 503 when enabled', async () => {
    getMaintenanceStatus.mockResolvedValue({ enabled: true, message: 'Migrating' });
    const response = await run('/jobs');
    expect(response.status).toBe(503);
    expect(response.headers.get('Retry-After')).toBe('300');
    expect(response.headers.get('x-middleware-rewrite')).toContain('/maintenance');
    expect(response.headers.get('Content-Security-Policy')).toBeTruthy();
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
    expect(response.headers.get('x-middleware-rewrite')).toBeNull();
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
