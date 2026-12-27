import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/app/actions/admin', () => ({
  fetchJob: vi.fn(),
  fetchUser: vi.fn(),
  updateJob: vi.fn(),
  deactivateJob: vi.fn(),
  hardDeleteJob: vi.fn(),
  grantAdmin: vi.fn(),
  revokeAdmin: vi.fn(),
  deactivateUser: vi.fn(),
  reactivateUser: vi.fn(),
  getUserClicks: vi.fn(),
  updateUserNotes: vi.fn(),
  deleteUser: vi.fn(),
}));
vi.mock('@/lib/admin-access.server', () => ({ getCurrentAdmin: vi.fn() }));

import { fetchJob, fetchUser } from '@/app/actions/admin';
import { getCurrentAdmin } from '@/lib/admin-access.server';
import AdminJobDetailPage from '@/app/admin/jobs/[id]/page';
import AdminUserDetailPage from '@/app/admin/users/[id]/page';

const id = '00000000-0000-4000-8000-000000001043';

describe('admin detail pages', () => {
  beforeEach(() => vi.clearAllMocks());

  it('loads a job by its UUID', async () => {
    vi.mocked(fetchJob).mockResolvedValue({ data: { id } as never });
    const page = await AdminJobDetailPage({ params: Promise.resolve({ id }) });
    expect(fetchJob).toHaveBeenCalledWith(id);
    expect(page.props.initialJob).toEqual({ id });
  });

  it.each(['..%2Fusers', '../users', 'not-a-uuid'])(
    'never sends a non-UUID job id (%s) to the backend',
    async (bad) => {
      const page = await AdminJobDetailPage({ params: Promise.resolve({ id: bad }) });
      expect(fetchJob).not.toHaveBeenCalled();
      expect(page.props.initialJob).toBeNull();
    }
  );

  it('loads the user and the current admin together', async () => {
    vi.mocked(fetchUser).mockResolvedValue({ data: { id } as never });
    vi.mocked(getCurrentAdmin).mockResolvedValue({ id: 'a1', role: 'admin' });
    const page = await AdminUserDetailPage({ params: Promise.resolve({ id }) });
    expect(page.props).toMatchObject({
      initialUser: { id },
      currentAdmin: { id: 'a1', role: 'admin' },
    });
  });

  it('treats a non-UUID user id as not found without calling the backend', async () => {
    vi.mocked(getCurrentAdmin).mockResolvedValue(null);
    const page = await AdminUserDetailPage({ params: Promise.resolve({ id: 'x/../y' }) });
    expect(fetchUser).not.toHaveBeenCalled();
    expect(page.props.initialUser).toBeNull();
    expect(page.props.loadError).toBeUndefined();
  });

  it('passes loadError for non-404 backend failures on job and user detail pages', async () => {
    vi.mocked(fetchJob).mockResolvedValue({ error: 'Service unavailable', status: 503 });
    const jobPage = await AdminJobDetailPage({ params: Promise.resolve({ id }) });
    expect(jobPage.props.initialJob).toBeNull();
    expect(jobPage.props.loadError).toBe('Service unavailable');

    vi.mocked(fetchUser).mockResolvedValue({ error: 'Not authenticated', status: 401 });
    vi.mocked(getCurrentAdmin).mockResolvedValue(null);
    const userPage = await AdminUserDetailPage({ params: Promise.resolve({ id }) });
    expect(userPage.props.initialUser).toBeNull();
    expect(userPage.props.loadError).toBe('Not authenticated');

    // Genuine 404 keeps loadError undefined so 404 renders.
    vi.mocked(fetchJob).mockResolvedValue({ error: 'Not found', status: 404 });
    const notFoundJob = await AdminJobDetailPage({ params: Promise.resolve({ id }) });
    expect(notFoundJob.props.loadError).toBeUndefined();
  });
});
