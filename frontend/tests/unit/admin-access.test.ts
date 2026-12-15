import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// requestBackend forwards the visitor's headers; these tests run outside a request.
vi.mock('next/headers', () => ({ headers: vi.fn(async () => new Headers()) }));
vi.mock('@/lib/auth.server', () => ({ getBackendToken: vi.fn() }));

import { getBackendToken } from '@/lib/auth.server';
import { getCurrentAdmin, verifyAdminAccess } from '@/lib/admin-access.server';

describe('verifyAdminAccess', () => {
  beforeEach(() => {
    vi.mocked(getBackendToken).mockResolvedValue({ ok: true, token: 't' });
  });
  afterEach(() => vi.unstubAllGlobals());

  it('grants access on success', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response('{}', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    await expect(verifyAdminAccess()).resolves.toBe('admin');
    // The identity endpoint, not a data list that runs a full query per page load.
    expect(String(fetchMock.mock.calls[0][0])).toMatch(/\/admin\/me$/);
  });

  it.each([401, 403])('denies on HTTP %s', async (status) => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('{}', { status })));
    await expect(verifyAdminAccess()).resolves.toBe('denied');
  });

  it('denies when there is no backend token', async () => {
    vi.mocked(getBackendToken).mockResolvedValue({ ok: false, reason: 'missing' });
    await expect(verifyAdminAccess()).resolves.toBe('denied');
  });

  it('reports 5xx as an error, not missing privileges', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('{}', { status: 503 })));
    await expect(verifyAdminAccess()).resolves.toBe('error');
  });

  it('reports network failures as an error', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new TypeError('fetch failed')));
    await expect(verifyAdminAccess()).resolves.toBe('error');
  });
});

describe('getCurrentAdmin', () => {
  beforeEach(() => {
    vi.mocked(getBackendToken).mockResolvedValue({ ok: true, token: 't' });
  });
  afterEach(() => vi.unstubAllGlobals());

  it('returns the id and role from /admin/me', async () => {
    const body = JSON.stringify({ id: 'a1', role: 'super_admin' });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(body, { status: 200 })));
    await expect(getCurrentAdmin()).resolves.toEqual({ id: 'a1', role: 'super_admin' });
  });

  it.each([
    ['a 403', () => Promise.resolve(new Response('{}', { status: 403 }))],
    [
      'an unexpected body',
      () => Promise.resolve(new Response('{"role":"owner"}', { status: 200 })),
    ],
    ['a network failure', () => Promise.reject(new TypeError('fetch failed'))],
  ])('returns null on %s', async (_label, impl) => {
    vi.stubGlobal('fetch', vi.fn(impl));
    await expect(getCurrentAdmin()).resolves.toBeNull();
  });
});
