import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/lib/api.server', () => ({
  backendFetch: vi.fn(),
  BackendError: class BackendError extends Error {
    constructor(
      public status: number,
      message: string
    ) {
      super(message);
      this.name = 'BackendError';
    }
  },
}));
const redirect = vi.hoisted(() =>
  vi.fn((url: string) => {
    throw new Error(`NEXT_REDIRECT ${url}`);
  })
);
vi.mock('next/navigation', () => ({ redirect }));

import { BackendError, backendFetch } from '@/lib/api.server';
import { loadHomeState, loadUnreadCount } from '@/lib/home-state.server';

const mockedBackendFetch = vi.mocked(backendFetch);

describe('home state', () => {
  beforeEach(() => {
    mockedBackendFetch.mockReset();
    redirect.mockClear();
  });

  it('loads the homepage state from one backend request', async () => {
    const state = { unread_count: 2, saved_job_ids: ['saved-1'], applied_job_ids: ['applied-1'] };
    mockedBackendFetch.mockResolvedValue(state);

    await expect(loadHomeState()).resolves.toEqual(state);
    expect(mockedBackendFetch).toHaveBeenCalledWith(
      '/users/me/home-state',
      { cache: 'no-store' },
      expect.anything()
    );
  });

  it('falls back to an empty homepage state when the backend is down', async () => {
    mockedBackendFetch.mockRejectedValue(new Error('down'));

    await expect(loadHomeState()).resolves.toEqual({
      unread_count: 0,
      saved_job_ids: [],
      applied_job_ids: [],
    });
    expect(redirect).not.toHaveBeenCalled();
  });

  it('clears an expired session from the homepage', async () => {
    mockedBackendFetch.mockRejectedValue(new BackendError(401, 'expired'));

    await expect(loadHomeState()).rejects.toThrow('NEXT_REDIRECT');
    expect(redirect).toHaveBeenCalledOnce();
  });

  it('reads the header badge from the unread-count endpoint', async () => {
    mockedBackendFetch.mockResolvedValue({ unread_count: 4 });

    await expect(loadUnreadCount()).resolves.toBe(4);
    expect(mockedBackendFetch).toHaveBeenCalledWith(
      '/users/me/notifications/unread-count',
      { cache: 'no-store' },
      expect.anything()
    );
  });

  it('never redirects from the header, even for an expired session', async () => {
    mockedBackendFetch.mockRejectedValue(new BackendError(401, 'expired'));

    await expect(loadUnreadCount()).resolves.toBe(0);
    expect(redirect).not.toHaveBeenCalled();
  });
});
