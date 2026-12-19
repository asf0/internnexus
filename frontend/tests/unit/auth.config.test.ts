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
  };
});

vi.mock('next-auth', () => ({ default: mocks.nextAuth }));
vi.mock('next/headers', () => ({ headers: vi.fn() }));
vi.mock('next-auth/providers/github', () => ({ default: mocks.github }));
vi.mock('next-auth/providers/google', () => ({ default: mocks.google }));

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

  // The backend rate-limits the OAuth exchange per client IP. Without the visitor's IP
  // every sign-in on the site shares this container's one bucket.
  const backendExchangeResponse = () =>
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
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(backendExchangeResponse()));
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
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(backendExchangeResponse()));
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

  it('ignores a non-OAuth account instead of exchanging it', async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    const config = mocks.nextAuth.mock.calls[0]![0];

    const token = await config.callbacks.jwt({
      token: {},
      account: { type: 'credentials', provider: 'credentials', providerAccountId: 'user-1' },
      trigger: 'signIn',
    });

    expect(token.backendToken).toBeUndefined();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('exchanges the Google (OIDC) sign-in for a backend token', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(backendExchangeResponse()));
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

  describe('refused sign-ins', () => {
    const account = () => ({
      type: 'oauth',
      provider: 'github',
      providerAccountId: 'p',
      access_token: 'provider-token',
    });
    const refusal = (status: number, body: unknown) =>
      new Response(JSON.stringify(body), {
        status,
        headers: { 'Content-Type': 'application/json' },
      });

    it('sends a new-provider sign-in on an existing email back with an explanation', async () => {
      vi.stubGlobal(
        'fetch',
        vi.fn().mockResolvedValue(
          refusal(409, {
            detail: { code: 'account_exists_other_provider', message: 'backend text' },
          })
        )
      );
      const config = mocks.nextAuth.mock.calls[0]![0];

      await expect(config.callbacks.signIn({ account: account() })).resolves.toBe(
        '/?auth=error&reason=account_exists_other_provider'
      );
    });

    it('sends a deactivated account back with an explanation', async () => {
      vi.stubGlobal(
        'fetch',
        vi
          .fn()
          .mockResolvedValue(
            refusal(403, { detail: { code: 'account_deactivated', message: 'x' } })
          )
      );
      const config = mocks.nextAuth.mock.calls[0]![0];

      await expect(config.callbacks.signIn({ account: account() })).resolves.toBe(
        '/?auth=error&reason=account_deactivated'
      );
    });

    it.each([
      ['an unknown code', 409, { detail: { code: 'something_else', message: 'secret' } }],
      ['a known code with the wrong status', 500, { detail: { code: 'account_deactivated' } }],
      ['a plain-string detail (current backend)', 403, { detail: 'Account is deactivated' }],
      ['a non-JSON body', 502, null],
    ])('does not surface %s', async (_name, status, body) => {
      vi.stubGlobal(
        'fetch',
        vi
          .fn()
          .mockResolvedValue(
            body === null
              ? new Response('<html>bad gateway</html>', { status })
              : refusal(status, body)
          )
      );
      const config = mocks.nextAuth.mock.calls[0]![0];
      const sharedAccount = account();

      await expect(config.callbacks.signIn({ account: sharedAccount })).resolves.toBe(true);
      // jwt fails exactly as before, with no backend text, reusing the same attempt.
      await expect(config.callbacks.jwt({ token: {}, account: sharedAccount })).rejects.toThrow(
        'Unable to establish backend session'
      );
      expect(fetch).toHaveBeenCalledTimes(1);
    });

    it('exchanges only once when signIn and jwt see the same account', async () => {
      vi.stubGlobal('fetch', vi.fn().mockResolvedValue(backendExchangeResponse()));
      const config = mocks.nextAuth.mock.calls[0]![0];
      const sharedAccount = account();

      await expect(config.callbacks.signIn({ account: sharedAccount })).resolves.toBe(true);
      const token = await config.callbacks.jwt({ token: {}, account: sharedAccount });

      expect(token).toMatchObject({ backendToken: 'backend-token', id: 'user-1' });
      expect(fetch).toHaveBeenCalledTimes(1);
    });

    it('lets non-OAuth accounts through without calling the backend', async () => {
      const fetchMock = vi.fn();
      vi.stubGlobal('fetch', fetchMock);
      const config = mocks.nextAuth.mock.calls[0]![0];

      await expect(
        config.callbacks.signIn({ account: { type: 'credentials', provider: 'credentials' } })
      ).resolves.toBe(true);
      expect(fetchMock).not.toHaveBeenCalled();
    });
  });
});
