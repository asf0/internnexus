import { beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => {
  process.env.AUTH_SECRET = 'test-auth-secret';
  delete process.env.GH_CLIENT_ID;
  delete process.env.GH_CLIENT_SECRET;
  delete process.env.GOOGLE_CLIENT_ID;
  delete process.env.GOOGLE_CLIENT_SECRET;
  return {
    nextAuth: vi.fn((_config: any) => ({
      handlers: {},
      signIn: vi.fn(),
      signOut: vi.fn(),
      auth: vi.fn(),
    })),
    github: vi.fn((options) => ({ id: 'github', options })),
    google: vi.fn((options) => ({ id: 'google', options })),
    credentials: vi.fn((options) => ({ id: 'credentials', options })),
  };
});

vi.mock('next-auth', () => ({ default: mocks.nextAuth }));
vi.mock('next/headers', () => ({ headers: vi.fn() }));
vi.mock('next-auth/providers/github', () => ({ default: mocks.github }));
vi.mock('next-auth/providers/google', () => ({ default: mocks.google }));
vi.mock('next-auth/providers/credentials', () => ({ default: mocks.credentials }));

import { headers } from 'next/headers';
import { getEnabledOAuthProviderNames } from '@/auth';

describe('Auth.js configuration', () => {
  beforeEach(() => {
    vi.unstubAllGlobals();
    vi.mocked(headers).mockReset();
    vi.mocked(headers).mockRejectedValue(new Error('outside a request scope'));
  });

  it('fails closed for partial provider credentials and enables complete pairs only', () => {
    expect(() => getEnabledOAuthProviderNames({ GH_CLIENT_ID: 'id' })).toThrow(
      /both a client ID and client secret/i
    );
    expect(
      getEnabledOAuthProviderNames({
        GH_CLIENT_ID: 'id',
        GH_CLIENT_SECRET: 'secret',
      })
    ).toEqual(['github']);
  });

  it('registers no OAuth providers when none are configured', () => {
    expect(mocks.github).not.toHaveBeenCalled();
    expect(mocks.google).not.toHaveBeenCalled();
    expect(mocks.credentials).toHaveBeenCalledOnce();
  });

  it('exchanges only provider and access_token with the backend', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ access_token: 'backend-token', user: { id: 'user-1' } }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        })
      )
    );
    const config = mocks.nextAuth.mock.calls[0]![0];

    await config.callbacks.jwt({
      token: {},
      account: {
        type: 'oauth',
        provider: 'github',
        providerAccountId: 'provider-user',
        access_token: 'provider-token',
        refresh_token: 'must-not-leave-frontend',
      },
    });

    expect(fetch).toHaveBeenCalledWith(
      expect.stringContaining('/auth/oauth/callback'),
      expect.objectContaining({
        body: JSON.stringify({ provider: 'github', access_token: 'provider-token' }),
      })
    );
  });

  // The backend rate-limits sign-in per client IP. Without the visitor's IP
  // every sign-in on the site shares this container's one bucket.
  const backendLoginResponse = () =>
    new Response(
      JSON.stringify({
        access_token: 'backend-token',
        user: { id: 'user-1', email: 'a@example.com', name: 'A' },
      }),
      { status: 200, headers: { 'Content-Type': 'application/json' } }
    );

  it('sends the visitor IP with the OAuth exchange', async () => {
    vi.mocked(headers).mockResolvedValue(
      new Headers({ 'cf-connecting-ip': '198.51.100.9' }) as never
    );
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(backendLoginResponse()));
    const config = mocks.nextAuth.mock.calls[0]![0];

    await config.callbacks.jwt({
      token: {},
      account: {
        type: 'oauth',
        provider: 'github',
        providerAccountId: 'p',
        access_token: 'provider-token',
      },
    });

    expect(vi.mocked(fetch).mock.calls[0]![1]!.headers).toEqual({
      'CF-Connecting-IP': '198.51.100.9',
      'Content-Type': 'application/json',
    });
  });

  it('still signs in when request headers are unavailable', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(backendLoginResponse()));
    const config = mocks.nextAuth.mock.calls[0]![0];

    const token = await config.callbacks.jwt({
      token: {},
      account: {
        type: 'oauth',
        provider: 'github',
        providerAccountId: 'p',
        access_token: 'provider-token',
      },
    });

    expect(token.backendToken).toBe('backend-token');
    expect(vi.mocked(fetch).mock.calls[0]![1]!.headers).toEqual({
      'Content-Type': 'application/json',
    });
  });

  it('sends the visitor IP from the sign-in request with the password login', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(backendLoginResponse()));
    const { authorize } = mocks.credentials.mock.calls[0]![0];

    const user = await authorize(
      { email: 'a@example.com', password: 'pw' },
      new Request('http://localhost/api/auth/callback/credentials', {
        headers: { 'cf-connecting-ip': '2001:db8::1', 'user-agent': 'UA/1' },
      })
    );

    expect(user).toMatchObject({ id: 'user-1', backendToken: 'backend-token' });
    expect(vi.mocked(fetch).mock.calls[0]![1]!.headers).toEqual({
      'CF-Connecting-IP': '2001:db8::1',
      'User-Agent': 'UA/1',
      'Content-Type': 'application/json',
    });
  });

  // Auth.js passes `account = { type: 'credentials', ... }` to jwt() on a
  // password sign-in too. It has no provider access token, so it must not be
  // sent to the OAuth exchange.
  it('keeps the backend token from a password sign-in', async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    const config = mocks.nextAuth.mock.calls[0]![0];

    const token = await config.callbacks.jwt({
      token: {},
      user: { id: 'user-1', backendToken: 'backend-token' },
      account: { type: 'credentials', provider: 'credentials', providerAccountId: 'user-1' },
      trigger: 'signIn',
    });

    expect(token).toMatchObject({ backendToken: 'backend-token', id: 'user-1' });
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('exchanges the Google (OIDC) sign-in for a backend token', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(backendLoginResponse()));
    const config = mocks.nextAuth.mock.calls[0]![0];

    const token = await config.callbacks.jwt({
      token: {},
      account: {
        type: 'oidc',
        provider: 'google',
        providerAccountId: 'p',
        access_token: 'provider-token',
      },
    });

    expect(token).toMatchObject({ backendToken: 'backend-token', id: 'user-1' });
    expect(fetch).toHaveBeenCalledWith(
      expect.stringContaining('/auth/oauth/callback'),
      expect.objectContaining({
        body: JSON.stringify({ provider: 'google', access_token: 'provider-token' }),
      })
    );
  });
});
