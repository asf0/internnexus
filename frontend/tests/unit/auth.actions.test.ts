import { beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  requestBackend: vi.fn(),
  signOut: vi.fn(),
  credentialAuth: true,
}));

vi.mock('@/lib/config', () => ({
  get ENABLE_CREDENTIAL_AUTH() {
    return mocks.credentialAuth;
  },
}));

vi.mock('@/auth', () => ({ signOut: mocks.signOut }));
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

import { logoutUser, registerUser } from '@/app/actions/auth';

describe('logoutUser', () => {
  beforeEach(() => {
    mocks.requestBackend.mockReset();
    mocks.signOut.mockReset();
  });

  it('revokes the backend session before clearing Auth.js', async () => {
    mocks.requestBackend.mockResolvedValue({ data: undefined });

    await expect(logoutUser()).resolves.toEqual({ success: true });
    expect(mocks.requestBackend).toHaveBeenCalledWith('/auth/logout', { method: 'POST' });
    expect(mocks.signOut).toHaveBeenCalledWith({ redirect: false });
    expect(mocks.requestBackend.mock.invocationCallOrder[0]).toBeLessThan(
      mocks.signOut.mock.invocationCallOrder[0]
    );
  });

  it('does not clear the cookie when revocation fails', async () => {
    mocks.requestBackend.mockResolvedValue({ failure: { status: 503, message: 'Unavailable' } });

    await expect(logoutUser()).resolves.toEqual({ success: false, error: 'Unavailable' });
    expect(mocks.signOut).not.toHaveBeenCalled();
  });

  it('clears an already-invalid session after a backend 401', async () => {
    mocks.requestBackend.mockResolvedValue({ failure: { status: 401, message: 'Invalid' } });

    await expect(logoutUser()).resolves.toEqual({ success: true });
    expect(mocks.signOut).toHaveBeenCalledOnce();
  });
});

describe('registerUser', () => {
  beforeEach(() => {
    mocks.requestBackend.mockReset();
    mocks.credentialAuth = true;
  });

  it('refuses to call the backend when email auth is disabled', async () => {
    mocks.credentialAuth = false;

    const result = await registerUser({
      email: 'a@example.com',
      password: 'Password123!',
      name: 'A',
    });

    expect(result.success).toBe(false);
    expect(mocks.requestBackend).not.toHaveBeenCalled();
  });

  it('forwards to the backend when email auth is enabled', async () => {
    mocks.requestBackend.mockResolvedValue({ data: {} });

    await registerUser({ email: 'a@example.com', password: 'Password123!', name: 'A' });

    expect(mocks.requestBackend).toHaveBeenCalledWith(
      '/auth/register',
      expect.objectContaining({ method: 'POST' }),
      undefined,
      { auth: 'none' }
    );
  });
});
