import { beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => {
  process.env.AUTH_SECRET = 'test-auth-secret';
  return {
    nextAuth: vi.fn((_config: any) => ({
      handlers: {},
      signIn: vi.fn(),
      signOut: vi.fn(),
      auth: vi.fn(),
    })),
    credentials: vi.fn((options) => ({ id: 'credentials', options })),
  };
});

vi.mock('next-auth', () => ({ default: mocks.nextAuth }));
vi.mock('next-auth/providers/github', () => ({ default: vi.fn() }));
vi.mock('next-auth/providers/google', () => ({ default: vi.fn() }));
vi.mock('next-auth/providers/credentials', () => ({ default: mocks.credentials }));

import { decodeJwtExp, isBackendTokenExpired, updateSessionToken } from '@/auth';

function makeJwt(payload: Record<string, unknown>): string {
  const b64 = (value: unknown) =>
    btoa(JSON.stringify(value)).replaceAll('+', '-').replaceAll('/', '_').replaceAll('=', '');
  return `${b64({ alg: 'HS256' })}.${b64(payload)}.sig`;
}

async function loadConfig() {
  vi.resetModules();
  mocks.nextAuth.mockClear();
  mocks.credentials.mockClear();
  await import('@/auth');
  return mocks.nextAuth.mock.calls[0]![0];
}

describe('backend token expiry', () => {
  it('decodes exp from an unverified JWT payload', () => {
    expect(decodeJwtExp(makeJwt({ exp: 1234 }))).toBe(1234);
    expect(decodeJwtExp('not-a-jwt')).toBeUndefined();
    expect(decodeJwtExp(makeJwt({ sub: 'x' }))).toBeUndefined();
    expect(decodeJwtExp(undefined)).toBeUndefined();
  });

  it('detects expiry only when an exp is recorded', () => {
    expect(isBackendTokenExpired({ backendTokenExp: 100 }, 101)).toBe(true);
    expect(isBackendTokenExpired({ backendTokenExp: 200 }, 101)).toBe(false);
    expect(isBackendTokenExpired({}, 101)).toBe(false);
  });

  it('returns null from the jwt callback once the backend token has expired', async () => {
    const config = await loadConfig();
    const nowSeconds = Math.floor(Date.now() / 1000);

    const expired = await config.callbacks.jwt({
      token: { backendToken: makeJwt({ exp: nowSeconds - 5 }), id: 'u1' },
    });
    expect(expired).toBeNull();

    const live = await config.callbacks.jwt({
      token: { backendToken: makeJwt({ exp: nowSeconds + 3600 }), id: 'u1' },
    });
    expect(live).toMatchObject({ id: 'u1', backendTokenExp: nowSeconds + 3600 });
  });

  it('records the expiry when a credentials user signs in', async () => {
    const config = await loadConfig();
    const exp = Math.floor(Date.now() / 1000) + 3600;
    const token = await config.callbacks.jwt({
      token: {},
      user: { id: 'u1', backendToken: makeJwt({ exp }) },
    });
    expect(token.backendTokenExp).toBe(exp);
  });
});

describe('session update sanitising', () => {
  it('accepts only a trimmed, length-capped name and never the picture', () => {
    const token: { name?: string | null; picture?: string | null } = {
      name: 'Old',
      picture: 'https://example.com/a.png',
    };

    updateSessionToken(token, { name: '  New Name  ', image: 'https://evil.example/x.png' });
    expect(token).toEqual({ name: 'New Name', picture: 'https://example.com/a.png' });

    updateSessionToken(token, { name: 'x'.repeat(500) });
    expect(token.name).toHaveLength(100);

    updateSessionToken(token, { name: { $ne: 1 } });
    updateSessionToken(token, 'garbage');
    updateSessionToken(token, { image: 'https://evil.example/x.png' });
    expect(token.name).toHaveLength(100);

    // Clearing the name in settings clears it in the session.
    updateSessionToken(token, { name: '   ' });
    expect(token.name).toBeNull();
    token.name = 'Someone';
    updateSessionToken(token, { name: null });
    expect(token.name).toBeNull();
  });
});

describe('credentials provider registration', () => {
  beforeEach(() => {
    vi.unstubAllEnvs();
  });

  it('registers Credentials by default', async () => {
    await loadConfig();
    expect(mocks.credentials).toHaveBeenCalledOnce();
  });

  it('does not register Credentials when NEXT_PUBLIC_ENABLE_CREDENTIAL_AUTH is false', async () => {
    vi.stubEnv('NEXT_PUBLIC_ENABLE_CREDENTIAL_AUTH', 'false');
    const config = await loadConfig();
    expect(mocks.credentials).not.toHaveBeenCalled();
    // OAuth providers may still be present, depending on which client IDs are set.
    expect(config.providers).not.toContainEqual(expect.objectContaining({ id: 'credentials' }));
  });
});
