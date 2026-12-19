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
vi.mock('@/lib/api.server', () => ({
  requestBackend: mocks.requestBackend,
  BackendError: class BackendError extends Error {
    constructor(
      public status: number,
      message: string
    ) {
      super(message);
    }
  },
}));

describe('GET /api/auth/expired', () => {
  beforeEach(() => {
    mocks.signOut.mockReset();
    mocks.getBackendToken.mockReset().mockResolvedValue({ ok: true, token: 't' });
    mocks.requestBackend.mockReset();
  });

  const call = async (next: string, cookie?: string) => {
    const { GET } = await import('@/app/api/auth/expired/route');
    const request = new Request(`http://x/api/auth/expired?next=${encodeURIComponent(next)}`);
    // happy-dom's Request drops a cookie header given to the constructor; Next's real one keeps it.
    if (cookie) request.headers.set('cookie', cookie);
    return GET(request);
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

  // A backend blip must not sign anyone out.
  it.each([
    ['429', { failure: { status: 429, message: 'slow down' } }],
    ['500', { failure: { status: 500, message: 'boom' } }],
    ['503', { failure: { status: 503, message: 'down' } }],
  ])('keeps the session when the backend answers %s', async (_name, result) => {
    mocks.requestBackend.mockResolvedValue(result);

    const response = await call('/profile');

    expect(mocks.signOut).not.toHaveBeenCalled();
    expect(new URL(response.headers.get('location')!).pathname).toBe('/profile');
  });

  it('keeps the session on a network error', async () => {
    mocks.requestBackend.mockRejectedValue(new Error('network down'));

    const response = await call('/profile');

    expect(mocks.signOut).not.toHaveBeenCalled();
    expect(new URL(response.headers.get('location')!).pathname).toBe('/profile');
  });

  it('clears the session on a 403 and on a thrown 401/403', async () => {
    mocks.requestBackend.mockResolvedValue({ failure: { status: 403, message: 'deactivated' } });
    await call('/');
    expect(mocks.signOut).toHaveBeenCalledTimes(1);

    const { BackendError } = await import('@/lib/api.server');
    mocks.requestBackend.mockRejectedValue(new BackendError(401, 'no token'));
    await call('/');
    expect(mocks.signOut).toHaveBeenCalledTimes(2);
  });

  // The caller already got a 401. If the check stays inconclusive and the page
  // sends the visitor straight back, the second pass signs out, so the
  // page -> here -> page bounce stops after one extra round trip.
  it('breaks a redirect loop: first inconclusive pass keeps the session, second clears it', async () => {
    mocks.requestBackend.mockResolvedValue({ failure: { status: 503, message: 'down' } });

    const first = await call('/profile');
    expect(mocks.signOut).not.toHaveBeenCalled();
    const setCookie = first.headers.get('set-cookie') ?? '';
    expect(setCookie).toContain('inx_session_check=1');
    expect(setCookie).toContain('Max-Age=30');

    const second = await call('/profile', 'inx_session_check=1');
    expect(mocks.signOut).toHaveBeenCalledTimes(1);
    expect(second.headers.get('set-cookie') ?? '').not.toContain('inx_session_check=1');
  });

  it('forgets the loop marker once the backend gives a conclusive answer', async () => {
    mocks.requestBackend.mockResolvedValue({ data: {} });

    const response = await call('/profile', 'inx_session_check=1');

    expect(mocks.signOut).not.toHaveBeenCalled();
    expect(response.headers.get('set-cookie') ?? '').toMatch(/inx_session_check=;/);
  });
});
