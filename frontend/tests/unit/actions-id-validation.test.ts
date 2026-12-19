import { beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  backendFetch: vi.fn(),
  requestBackend: vi.fn(),
}));

vi.mock('@/lib/api.server', () => ({
  backendFetch: mocks.backendFetch,
  requestBackend: mocks.requestBackend,
  createAuthHeaders: vi.fn(() => ({})),
  getClientForwardHeaders: vi.fn(async () => ({})),
  BackendError: class BackendError extends Error {
    constructor(
      public status: number,
      message: string
    ) {
      super(message);
    }
  },
}));
vi.mock('@/lib/auth.server', () => ({
  getBackendToken: vi.fn(async () => ({ ok: true, token: 't' })),
}));
vi.mock('@/lib/maintenance.server', () => ({ resetMaintenanceCache: vi.fn() }));
vi.mock('@/app/actions/auth', () => ({ logoutUser: vi.fn() }));
vi.mock('next/cache', () => ({ revalidatePath: vi.fn() }));
vi.mock('next/navigation', () => ({ redirect: vi.fn() }));

import * as user from '@/app/actions/user';
import * as adminJobs from '@/app/actions/admin/jobs';
import * as adminUsers from '@/app/actions/admin/users';
import * as adminClicks from '@/app/actions/admin/clicks';
import * as adminSystem from '@/app/actions/admin/system';
import * as match from '@/app/actions/match';

const UUID = '75079d3a-4ffb-4ffb-9340-8f74cdfe73bf';
const BAD_IDS = ['../../me', '..', '', 'abc', `${UUID}/../x`, `${UUID}?x=1`, `${UUID}#`, '%2e%2e'];

function expectNoBackendCall() {
  expect(mocks.backendFetch).not.toHaveBeenCalled();
  expect(mocks.requestBackend).not.toHaveBeenCalled();
}

beforeEach(() => {
  mocks.backendFetch.mockReset().mockResolvedValue(undefined);
  mocks.requestBackend.mockReset().mockResolvedValue({ data: {} });
});

describe('user actions reject non-UUID ids without calling the backend', () => {
  const cases: [string, (id: string) => Promise<unknown>][] = [
    ['markNotificationRead', user.markNotificationRead],
    ['deleteNotification', user.deleteNotification],
    ['saveJob', user.saveJob],
    ['unsaveJob', user.unsaveJob],
    ['markApplied', user.markApplied],
    ['unmarkApplied', user.unmarkApplied],
    ['revokeMCPApiKey', user.revokeMCPApiKey],
  ];

  it.each(cases)('%s', async (_name, action) => {
    for (const id of BAD_IDS) {
      await expect(action(id)).resolves.toMatchObject({
        success: false,
        error: expect.any(String),
      });
    }
    expectNoBackendCall();
  });

  it.each(cases)('%s still calls the backend for a UUID', async (_name, action) => {
    await expect(action(UUID)).resolves.toEqual({ success: true });
    expect(mocks.backendFetch).toHaveBeenCalledTimes(1);
    expect(mocks.backendFetch.mock.calls[0][0]).toContain(UUID);
  });
});

describe('admin actions reject non-UUID ids without calling the backend', () => {
  const cases: [string, (id: string) => Promise<unknown>][] = [
    ['fetchJob', adminJobs.fetchJob],
    ['updateJob', (id) => adminJobs.updateJob(id, {})],
    ['deactivateJob', adminJobs.deactivateJob],
    ['hardDeleteJob', adminJobs.hardDeleteJob],
    ['fetchUser', adminUsers.fetchUser],
    ['grantAdmin', (id) => adminUsers.grantAdmin(id, 'admin')],
    ['revokeAdmin', adminUsers.revokeAdmin],
    ['deactivateUser', adminUsers.deactivateUser],
    ['reactivateUser', adminUsers.reactivateUser],
    ['deleteUser', adminUsers.deleteUser],
    ['getUserClicks', (id) => adminUsers.getUserClicks(id)],
    ['updateUserNotes', (id) => adminUsers.updateUserNotes(id, null)],
    ['revokeMcpKey', adminSystem.revokeMcpKey],
  ];

  it.each(cases)('%s', async (_name, action) => {
    for (const id of BAD_IDS) {
      await expect(action(id)).resolves.toMatchObject({ error: expect.any(String) });
    }
    expectNoBackendCall();
  });

  it.each(cases)('%s still calls the backend for a UUID', async (_name, action) => {
    await action(UUID);
    expect(mocks.requestBackend).toHaveBeenCalledTimes(1);
    expect(mocks.requestBackend.mock.calls[0][0]).toContain(UUID);
  });
});

describe('fetchDayClickStats', () => {
  it.each(['../users', '2024-13-01', '2024-02-30', '2024-1-1', '', '2024-01-01/../x'])(
    'rejects %j',
    async (date) => {
      await expect(adminClicks.fetchDayClickStats(date)).resolves.toEqual({
        error: 'Invalid date',
      });
      expectNoBackendCall();
    }
  );

  it('passes a valid date through', async () => {
    await adminClicks.fetchDayClickStats('2024-02-29');
    expect(mocks.requestBackend.mock.calls[0][0]).toBe('/admin/clicks/date/2024-02-29');
  });
});

describe('match session ids', () => {
  it('fetchMatchPage reports an expired session for a non-UUID id', async () => {
    const result = await match.fetchMatchPage('../../users/me');
    expect(result).toMatchObject({ matches: [], code: 'match_expired' });
    expectNoBackendCall();
  });

  it('fetchMatchFacets returns null for a non-UUID id', async () => {
    await expect(match.fetchMatchFacets('..')).resolves.toBeNull();
    expectNoBackendCall();
  });

  it('calls the backend for a UUID session', async () => {
    await match.fetchMatchPage(UUID);
    await match.fetchMatchFacets(UUID);
    expect(mocks.backendFetch.mock.calls.map((c) => c[0])).toEqual([
      expect.stringContaining(`/match/${UUID}?`),
      expect.stringContaining(`/match/${UUID}/facets?`),
    ]);
  });
});
