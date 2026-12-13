import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  getMaintenanceStatus,
  isMaintenanceExemptPath,
  resetMaintenanceCache,
} from '@/lib/maintenance.server';

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

describe('getMaintenanceStatus', () => {
  beforeEach(() => {
    resetMaintenanceCache();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  it('returns the backend state', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(jsonResponse({ enabled: true, message: 'Migrating' })))
    );
    await expect(getMaintenanceStatus()).resolves.toEqual({ enabled: true, message: 'Migrating' });
  });

  it('caches within the TTL and shares concurrent fetches', async () => {
    const fetchMock = vi.fn(() => Promise.resolve(jsonResponse({ enabled: false, message: null })));
    vi.stubGlobal('fetch', fetchMock);

    await Promise.all([getMaintenanceStatus(), getMaintenanceStatus()]);
    await getMaintenanceStatus();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('re-fetches after the TTL', async () => {
    vi.useFakeTimers();
    const fetchMock = vi.fn(() => Promise.resolve(jsonResponse({ enabled: false, message: null })));
    vi.stubGlobal('fetch', fetchMock);

    await getMaintenanceStatus();
    vi.advanceTimersByTime(6_000);
    await getMaintenanceStatus();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it.each([
    ['network error', () => Promise.reject(new Error('ECONNREFUSED'))],
    ['5xx', () => Promise.resolve(jsonResponse({ detail: 'boom' }, 500))],
    ['malformed body', () => Promise.resolve(jsonResponse({ nope: true }))],
  ])('fails open on %s', async (_label, impl) => {
    vi.stubGlobal('fetch', vi.fn(impl));
    await expect(getMaintenanceStatus()).resolves.toEqual({ enabled: false, message: null });
  });
});

describe('isMaintenanceExemptPath', () => {
  it.each([
    ['/admin', true],
    ['/admin/maintenance', true],
    ['/maintenance', true],
    ['/icon', true],
    ['/administrator', false],
    ['/', false],
    ['/jobs/123', false],
    ['/sitemap.xml', false],
  ])('%s -> %s', (path, exempt) => {
    expect(isMaintenanceExemptPath(path)).toBe(exempt);
  });
});

describe('resetMaintenanceCache', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('does not let a fetch started before the reset overwrite the cache', async () => {
    resetMaintenanceCache();
    let resolveStale!: (r: Response) => void;
    const fetchMock = vi
      .fn()
      .mockImplementationOnce(() => new Promise<Response>((r) => (resolveStale = r)))
      .mockImplementation(() => Promise.resolve(jsonResponse({ enabled: false, message: null })));
    vi.stubGlobal('fetch', fetchMock);

    const stale = getMaintenanceStatus();
    resetMaintenanceCache();
    resolveStale(jsonResponse({ enabled: true, message: 'old' }));
    await stale;

    await expect(getMaintenanceStatus()).resolves.toEqual({ enabled: false, message: null });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});
