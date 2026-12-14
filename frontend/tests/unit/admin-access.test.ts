import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// requestBackend forwards the visitor's headers; these tests run outside a request.
vi.mock('next/headers', () => ({ headers: vi.fn(async () => new Headers()) }));
vi.mock('@/lib/auth.server', () => ({ getBackendToken: vi.fn() }));

import { getBackendToken } from '@/lib/auth.server';
import { verifyAdminAccess } from '@/lib/admin-access.server';

describe('verifyAdminAccess', () => {
  beforeEach(() => {
    vi.mocked(getBackendToken).mockResolvedValue({ ok: true, token: 't' });
  });
  afterEach(() => vi.unstubAllGlobals());

  it('grants access on success', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('{}', { status: 200 })));
    await expect(verifyAdminAccess()).resolves.toBe('admin');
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
