import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  getMaintenanceStatus,
  isAdminToken,
  isMaintenanceExemptPath,
  resetAdminCheckCache,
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
    ['/icon/192', true],
    ['/apple-icon', true],
    ['/apple-icon/512', true],
    ['/robots.txt', true],
    ['/sitemap.xml', true],
    ['/sitemap-index.xml', true],
    ['/sitemap/0.xml', true],
    ['/sitemap/hubs.xml', true],
    ['/llms.txt', true],
    ['/og', true],
    ['/manifest.webmanifest', true],
    ['/iconography', false],
    ['/icons', false],
    ['/sitemaps/0.xml', false],
    ['/robots.txt/x', false],
    ['/sitemap.xml/x', false],
    ['/llms.txt/x', false],
    ['/ogre', false],
    ['/og/x', false],
    ['/administrator', false],
    ['/', false],
    ['/jobs/123', false],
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

describe('isAdminToken', () => {
  beforeEach(() => {
    resetAdminCheckCache();
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('asks /admin/me with the bearer token and caches a yes', async () => {
    const fetchMock = vi.fn(() => Promise.resolve(jsonResponse({ id: 'u', role: 'admin' })));
    vi.stubGlobal('fetch', fetchMock);

    await expect(isAdminToken('tok')).resolves.toBe(true);
    await expect(isAdminToken('tok')).resolves.toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toMatch(/\/admin\/me$/);
    expect(new Headers(init.headers).get('Authorization')).toBe('Bearer tok');
  });

  it('re-checks after the TTL', async () => {
    vi.useFakeTimers();
    const fetchMock = vi.fn(() => Promise.resolve(jsonResponse({ id: 'u', role: 'admin' })));
    vi.stubGlobal('fetch', fetchMock);

    await isAdminToken('tok');
    vi.advanceTimersByTime(61_000);
    await isAdminToken('tok');
    expect(fetchMock).toHaveBeenCalledTimes(2);
    vi.useRealTimers();
  });

  it('bounds the cache by evicting the oldest token', async () => {
    const fetchMock = vi.fn(() => Promise.resolve(jsonResponse({ id: 'u', role: 'admin' })));
    vi.stubGlobal('fetch', fetchMock);

    for (let i = 0; i <= 200; i++) await isAdminToken(`tok-${i}`);
    expect(fetchMock).toHaveBeenCalledTimes(201);
    await isAdminToken('tok-200'); // newest: still cached
    expect(fetchMock).toHaveBeenCalledTimes(201);
    await isAdminToken('tok-0'); // oldest: evicted
    expect(fetchMock).toHaveBeenCalledTimes(202);
  });

  it.each([401, 403])('caches a %i as not an admin', async (status) => {
    const fetchMock = vi.fn(() => Promise.resolve(jsonResponse({ detail: 'no' }, status)));
    vi.stubGlobal('fetch', fetchMock);

    await expect(isAdminToken('tok')).resolves.toBe(false);
    await expect(isAdminToken('tok')).resolves.toBe(false);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it.each([
    ['5xx', () => Promise.resolve(jsonResponse({ detail: 'boom' }, 500))],
    ['network error', () => Promise.reject(new Error('ECONNREFUSED'))],
  ])('fails closed on %s without caching it', async (_label, impl) => {
    const fetchMock = vi.fn(impl);
    vi.stubGlobal('fetch', fetchMock);

    await expect(isAdminToken('tok')).resolves.toBe(false);
    await expect(isAdminToken('tok')).resolves.toBe(false);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("forwards the visitor's headers so the backend rate-limits per visitor", async () => {
    const fetchMock = vi.fn(() => Promise.resolve(jsonResponse({ id: 'u', role: 'admin' })));
    vi.stubGlobal('fetch', fetchMock);

    await isAdminToken('tok', { 'CF-Connecting-IP': '203.0.113.7', Authorization: 'Bearer evil' });
    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    const headers = new Headers(init.headers);
    expect(headers.get('CF-Connecting-IP')).toBe('203.0.113.7');
    expect(headers.get('Authorization')).toBe('Bearer tok');
  });

  it('never lets a forwarded authorization header replace the token, in any case', async () => {
    const fetchMock = vi.fn(() => Promise.resolve(jsonResponse({ id: 'u', role: 'admin' })));
    vi.stubGlobal('fetch', fetchMock);

    await isAdminToken('tok', { authorization: 'Bearer evil' });
    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(new Headers(init.headers).get('Authorization')).toBe('Bearer tok');
  });

  it('keeps a cached no through a 429 rather than guessing yes', async () => {
    vi.useFakeTimers();
    const fetchMock = vi.fn(() => Promise.resolve(jsonResponse({ detail: 'no' }, 403)));
    vi.stubGlobal('fetch', fetchMock);
    await expect(isAdminToken('tok')).resolves.toBe(false);

    fetchMock.mockImplementation(() => Promise.resolve(jsonResponse({ detail: 'slow' }, 429)));
    vi.advanceTimersByTime(2 * 60_000);
    await expect(isAdminToken('tok')).resolves.toBe(false);
    vi.useRealTimers();
  });

  it.each([
    ['429', () => Promise.resolve(jsonResponse({ detail: 'slow down' }, 429))],
    ['5xx', () => Promise.resolve(jsonResponse({ detail: 'boom' }, 503))],
    ['network error', () => Promise.reject(new Error('ECONNREFUSED'))],
  ])('keeps a known answer through a %s for ten minutes', async (_label, impl) => {
    vi.useFakeTimers();
    const fetchMock = vi.fn(() => Promise.resolve(jsonResponse({ id: 'u', role: 'admin' })));
    vi.stubGlobal('fetch', fetchMock);
    await expect(isAdminToken('tok')).resolves.toBe(true);

    fetchMock.mockImplementation(impl as never);
    vi.advanceTimersByTime(5 * 60_000);
    await expect(isAdminToken('tok')).resolves.toBe(true);
    vi.advanceTimersByTime(6 * 60_000);
    await expect(isAdminToken('tok')).resolves.toBe(false);
    vi.useRealTimers();
  });
});
