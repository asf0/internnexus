import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  requestBackend: vi.fn(),
  signOut: vi.fn(),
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

import { logoutUser } from '@/app/actions/auth';

describe('logoutUser', () => {
  beforeEach(() => {
    mocks.requestBackend.mockReset();
    mocks.signOut.mockReset();
  });

  afterEach(() => {
    vi.restoreAllMocks();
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

  it.each([
    [503, true],
    [429, true],
    [401, false],
  ])(
    'still clears the local session when revocation returns %i (logs error: %s)',
    async (status, shouldLog) => {
      const errorSpy = vi.spyOn(console, 'error').mockImplementation(() => {});
      mocks.requestBackend.mockResolvedValue({ failure: { status, message: 'Unavailable' } });

      await expect(logoutUser()).resolves.toEqual({ success: true });
      expect(mocks.signOut).toHaveBeenCalledWith({ redirect: false });
      if (shouldLog) {
        expect(errorSpy).toHaveBeenCalledWith('Backend logout failed:', status, 'Unavailable');
      } else {
        expect(errorSpy).not.toHaveBeenCalled();
      }
    }
  );

  it('still clears the local session when the backend call throws', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    mocks.requestBackend.mockRejectedValue(new Error('network down'));

    await expect(logoutUser()).resolves.toEqual({ success: true });
    expect(mocks.signOut).toHaveBeenCalledOnce();
  });

  it('reports failure only when clearing the local session fails', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    mocks.requestBackend.mockResolvedValue({ data: undefined });
    mocks.signOut.mockRejectedValue(new Error('boom'));

    await expect(logoutUser()).resolves.toMatchObject({ success: false });
  });
});
