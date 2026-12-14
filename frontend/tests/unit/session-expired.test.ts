import { beforeEach, describe, expect, it, vi } from 'vitest';
import { safeReturnPath, sessionExpiredUrl } from '@/lib/session-expired';

describe('session-expired helpers', () => {
  it('only allows same-site relative return paths', () => {
    expect(safeReturnPath('/profile')).toBe('/profile');
    expect(safeReturnPath('//evil.example')).toBe('/');
    expect(safeReturnPath('https://evil.example')).toBe('/');
    expect(safeReturnPath('/\\evil.example')).toBe('/');
    expect(safeReturnPath('/\t/evil.example')).toBe('/');
    expect(safeReturnPath('/\n/evil.example')).toBe('/');
    expect(safeReturnPath(null)).toBe('/');
  });

  it('builds the expiry route URL', () => {
    expect(sessionExpiredUrl('/settings')).toBe('/api/auth/expired?next=%2Fsettings');
  });
});

const mocks = vi.hoisted(() => ({
  signOut: vi.fn(),
  getBackendToken: vi.fn(),
  requestBackend: vi.fn(),
}));
vi.mock('@/auth', () => ({ signOut: mocks.signOut }));
vi.mock('@/lib/auth.server', () => ({ getBackendToken: mocks.getBackendToken }));
vi.mock('@/lib/api.server', () => ({ requestBackend: mocks.requestBackend }));

describe('GET /api/auth/expired', () => {
  beforeEach(() => {
    mocks.signOut.mockReset();
    mocks.getBackendToken.mockReset().mockResolvedValue({ ok: true, token: 't' });
    mocks.requestBackend.mockReset();
  });

  const call = async (next: string) => {
    const { GET } = await import('@/app/api/auth/expired/route');
    return GET(new Request(`http://x/api/auth/expired?next=${encodeURIComponent(next)}`));
  };

  it('clears a session the backend rejects and redirects to a safe path', async () => {
    mocks.requestBackend.mockResolvedValue({ failure: { status: 401, message: 'revoked' } });

    const response = await call('//evil.example');

    expect(mocks.signOut).toHaveBeenCalledWith({ redirect: false });
    expect(response.status).toBe(307);
    expect(new URL(response.headers.get('location')!).pathname).toBe('/');
  });

  it('clears a session that has no usable backend token', async () => {
    mocks.getBackendToken.mockResolvedValue({ ok: false, reason: 'invalid' });

    await call('/profile');

    expect(mocks.signOut).toHaveBeenCalled();
    expect(mocks.requestBackend).not.toHaveBeenCalled();
  });

  // A third-party link to this GET route must not sign a valid user out.
  it('keeps a session the backend still accepts', async () => {
    mocks.requestBackend.mockResolvedValue({ data: {} });

    const response = await call('/settings');

    expect(mocks.signOut).not.toHaveBeenCalled();
    expect(new URL(response.headers.get('location')!).pathname).toBe('/settings');
  });

  // The caller already got a 401; keeping the session on an inconclusive
  // check would send it straight back here in a loop.
  it('clears the session when the check is inconclusive', async () => {
    mocks.requestBackend.mockRejectedValue(new Error('network down'));
    await call('/');
    expect(mocks.signOut).toHaveBeenCalledTimes(1);

    mocks.requestBackend.mockResolvedValue({ failure: { status: 503, message: 'down' } });
    await call('/');
    expect(mocks.signOut).toHaveBeenCalledTimes(2);
  });
});
