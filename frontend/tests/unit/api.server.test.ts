import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { z } from 'zod';
import {
  createAuthHeaders,
  requireBackendToken,
  parseBackendError,
  requestBackend,
  backendFetch,
  BackendError,
  getClientForwardHeaders,
} from '@/lib/api.server';
import { headers } from 'next/headers';

vi.mock('next/headers', () => ({ headers: vi.fn() }));

vi.mock('@/lib/auth.server', () => ({
  getBackendToken: vi.fn(),
}));

import { getBackendToken } from '@/lib/auth.server';

const mockedGetBackendToken = vi.mocked(getBackendToken);

describe('api.server helpers', () => {
  beforeEach(() => {
    mockedGetBackendToken.mockReset();
    vi.mocked(headers).mockReset();
    vi.mocked(headers).mockResolvedValue(new Headers() as never);
    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.resolve(new Response('{}', { status: 200 })))
    );
    vi.spyOn(console, 'error').mockImplementation(() => {});
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  describe('createAuthHeaders', () => {
    it('builds Bearer headers and merges extra headers', () => {
      expect(createAuthHeaders('token123')).toEqual({ Authorization: 'Bearer token123' });
      expect(createAuthHeaders('token123', { 'X-Custom': 'value' })).toEqual({
        Authorization: 'Bearer token123',
        'X-Custom': 'value',
      });
    });
  });

  describe('requireBackendToken', () => {
    it('returns the token when present', async () => {
      mockedGetBackendToken.mockResolvedValue({ ok: true, token: 'valid-token' });
      await expect(requireBackendToken()).resolves.toBe('valid-token');
    });

    it('throws a BackendError when token is missing', async () => {
      mockedGetBackendToken.mockResolvedValue({ ok: false, reason: 'missing' });
      await expect(requireBackendToken()).rejects.toThrow(BackendError);
      await expect(requireBackendToken()).rejects.toMatchObject({
        status: 401,
        message: 'Not authenticated',
      });
    });
  });

  describe('parseBackendError', () => {
    it('extracts detail from a JSON error body', async () => {
      const response = new Response(JSON.stringify({ detail: 'Bad request' }), { status: 400 });
      await expect(parseBackendError(response)).resolves.toBe('Bad request');
    });

    it('falls back to status text when body is not JSON', async () => {
      const response = new Response('plain text', { status: 503 });
      await expect(parseBackendError(response)).resolves.toBe('Request failed (503)');
    });

    it('extracts FastAPI 422 validation error arrays and falls back to status text for empty objects', async () => {
      const validationRes = new Response(
        JSON.stringify({
          detail: [{ loc: ['body', 'apply_url'], msg: 'apply_url must be http or https' }],
        }),
        { status: 422 }
      );
      await expect(parseBackendError(validationRes)).resolves.toBe(
        'apply_url must be http or https'
      );

      const emptyJsonRes = new Response(JSON.stringify({}), { status: 500 });
      await expect(parseBackendError(emptyJsonRes)).resolves.toBe('Request failed (500)');
    });
  });

  describe('backendFetch', () => {
    it('returns parsed JSON on success', async () => {
      mockedGetBackendToken.mockResolvedValue({ ok: true, token: 'token' });
      const data = { id: '1', title: 'Job' };
      vi.stubGlobal(
        'fetch',
        vi.fn(() =>
          Promise.resolve(
            new Response(JSON.stringify(data), {
              status: 200,
              headers: { 'Content-Type': 'application/json' },
            })
          )
        )
      );

      const result = await backendFetch<{ id: string; title: string }>('/jobs/1');
      expect(result).toEqual(data);
      expect(fetch).toHaveBeenCalledWith(
        expect.stringContaining('/jobs/1'),
        expect.objectContaining({
          headers: { Authorization: 'Bearer token' },
          cache: 'no-store',
        })
      );
    });

    it('validates response against a Zod schema', async () => {
      mockedGetBackendToken.mockResolvedValue({ ok: true, token: 'token' });
      const schema = z.object({ id: z.string(), count: z.coerce.number() });
      vi.stubGlobal(
        'fetch',
        vi.fn(() =>
          Promise.resolve(
            new Response(JSON.stringify({ id: '1', count: '42', extra: 'ignored' }), {
              status: 200,
              headers: { 'Content-Type': 'application/json' },
            })
          )
        )
      );

      const result = await backendFetch('/jobs/1', {}, schema);
      expect(result).toEqual({ id: '1', count: 42 });
    });

    it('accepts a successful 204 response without parsing JSON', async () => {
      mockedGetBackendToken.mockResolvedValue({ ok: true, token: 'token' });
      vi.stubGlobal(
        'fetch',
        vi.fn(() => Promise.resolve(new Response(null, { status: 204 })))
      );

      await expect(
        backendFetch<void>('/users/me/mcp-keys/key-1', { method: 'DELETE' })
      ).resolves.toBeUndefined();
    });

    it('throws BackendError on non-ok response', async () => {
      mockedGetBackendToken.mockResolvedValue({ ok: true, token: 'token' });
      vi.stubGlobal(
        'fetch',
        vi.fn(() =>
          Promise.resolve(new Response(JSON.stringify({ detail: 'Not found' }), { status: 404 }))
        )
      );

      await expect(backendFetch('/jobs/1')).rejects.toThrow(BackendError);
      await expect(backendFetch('/jobs/1')).rejects.toMatchObject({
        status: 404,
        message: 'Not found',
      });
    });

    it('throws BackendError when schema validation fails', async () => {
      mockedGetBackendToken.mockResolvedValue({ ok: true, token: 'token' });
      const schema = z.object({ id: z.string() });
      vi.stubGlobal(
        'fetch',
        vi.fn(() =>
          Promise.resolve(
            new Response(JSON.stringify({ unexpected: true }), {
              status: 200,
              headers: { 'Content-Type': 'application/json' },
            })
          )
        )
      );

      await expect(backendFetch('/jobs/1', {}, schema)).rejects.toThrow(BackendError);
      await expect(backendFetch('/jobs/1', {}, schema)).rejects.toMatchObject({
        message: 'Invalid response from server',
      });
    });
  });

  describe('requestBackend auth modes', () => {
    it('does not resolve a token for anonymous requests', async () => {
      await requestBackend('/auth/register', { method: 'POST' }, undefined, { auth: 'none' });

      expect(mockedGetBackendToken).not.toHaveBeenCalled();
      expect(fetch).toHaveBeenCalledWith(
        expect.stringContaining('/auth/register'),
        expect.objectContaining({ headers: {}, cache: 'no-store' })
      );
    });

    it('uses a single token attempt for optional authentication', async () => {
      mockedGetBackendToken.mockResolvedValue({ ok: true, token: 'token' });

      await requestBackend('/jobs/1/click', {}, undefined, { auth: 'optional' });

      expect(mockedGetBackendToken).toHaveBeenCalledWith();
      expect(fetch).toHaveBeenCalledWith(
        expect.stringContaining('/jobs/1/click'),
        expect.objectContaining({ headers: { Authorization: 'Bearer token' } })
      );
    });
  });
});

describe('requestBackend visitor attribution', () => {
  beforeEach(() => {
    vi.mocked(headers).mockResolvedValue(
      new Headers({ 'cf-connecting-ip': '198.51.100.9', 'user-agent': 'UA/1' }) as never
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  // The backend rate-limits per client IP and path; without the visitor's IP
  // every signed-in render shares one bucket per /users/me* path.
  it('sends the visitor IP with the bearer token', async () => {
    vi.mocked(getBackendToken).mockResolvedValue({ ok: true, token: 'tok' });
    const fetchMock = vi.fn(async () => new Response('{}', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);

    await requestBackend('/users/me/home-state');

    expect((fetchMock.mock.calls[0] as unknown[])[1]).toMatchObject({
      headers: {
        'CF-Connecting-IP': '198.51.100.9',
        'User-Agent': 'UA/1',
        Authorization: 'Bearer tok',
      },
    });
  });

  it('lets explicit caller headers win over the forwarded ones', async () => {
    const fetchMock = vi.fn(async () => new Response('{}', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);

    await requestBackend(
      '/auth/register',
      { method: 'POST', headers: { 'Content-Type': 'application/json', 'User-Agent': 'Mine' } },
      undefined,
      { auth: 'none' }
    );

    expect((fetchMock.mock.calls[0] as unknown[])[1]).toMatchObject({
      headers: {
        'CF-Connecting-IP': '198.51.100.9',
        'User-Agent': 'Mine',
        'Content-Type': 'application/json',
      },
    });
  });
});

describe('getClientForwardHeaders', () => {
  const withHeaders = (init: Record<string, string>) =>
    vi.mocked(headers).mockResolvedValue(new Headers(init) as never);

  it('forwards a valid CF-Connecting-IP and the user agent', async () => {
    withHeaders({ 'cf-connecting-ip': '198.51.100.9', 'user-agent': 'UA/1' });
    await expect(getClientForwardHeaders()).resolves.toEqual({
      'CF-Connecting-IP': '198.51.100.9',
      'User-Agent': 'UA/1',
    });
  });

  it('ignores X-Forwarded-For and malformed CF-Connecting-IP values', async () => {
    withHeaders({ 'x-forwarded-for': '203.0.113.5', 'cf-connecting-ip': 'not-an-ip' });
    await expect(getClientForwardHeaders()).resolves.toEqual({});
  });

  it('accepts IPv6 and truncates long user agents', async () => {
    withHeaders({ 'cf-connecting-ip': '2001:db8::1', 'user-agent': 'a'.repeat(900) });
    const out = await getClientForwardHeaders();
    expect(out['CF-Connecting-IP']).toBe('2001:db8::1');
    expect(out['User-Agent']).toHaveLength(500);
  });
});
