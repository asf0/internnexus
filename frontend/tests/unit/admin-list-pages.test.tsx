import { cleanup, render as renderElement, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/lib/auth.server', () => ({
  getBackendToken: vi.fn(async () => ({ ok: true, token: 't' })),
}));
vi.mock('@/app/actions/admin', () => ({
  fetchJobs: vi.fn(),
  fetchJobCategories: vi.fn(),
  fetchUsers: vi.fn(),
  bulkJobAction: vi.fn(),
  exportUsers: vi.fn(),
  createJob: vi.fn(),
}));

import { fetchJobCategories, fetchJobs, fetchUsers } from '@/app/actions/admin';
import { getBackendToken } from '@/lib/auth.server';
import AdminJobsPage from '@/app/admin/jobs/page';
import AdminUsersPage from '@/app/admin/users/page';

const list = { items: [], total: 0, page: 1, page_size: 20, total_pages: 0 };

describe('admin jobs page', () => {
  beforeEach(() => vi.clearAllMocks());

  it('loads jobs and categories at the same time from the URL filters', async () => {
    let inFlight = 0;
    let maxInFlight = 0;
    const track =
      <T,>(value: T) =>
      async () => {
        inFlight += 1;
        maxInFlight = Math.max(maxInFlight, inFlight);
        await new Promise((resolve) => setTimeout(resolve, 5));
        inFlight -= 1;
        return value;
      };
    vi.mocked(fetchJobs).mockImplementation(track({ data: list }));
    vi.mocked(fetchJobCategories).mockImplementation(track({ data: ['data_science'] }));

    const page = await AdminJobsPage({
      searchParams: Promise.resolve({
        page: '3',
        search: 'intern',
        is_active: 'false',
        job_type: 'internship',
        sort_by: 'title',
        sort_order: 'asc',
      }),
    });

    expect(maxInFlight).toBe(2);
    expect(fetchJobs).toHaveBeenCalledWith(
      expect.objectContaining({
        page: 3,
        pageSize: 20,
        search: 'intern',
        isActive: false,
        jobType: 'internship',
        sortBy: 'title',
        sortOrder: 'asc',
      })
    );
    expect(page.props.categories).toEqual(['data_science']);
    expect(page.props.filters).toMatchObject({ page: 3, isActive: 'false', sortBy: 'title' });
  });

  it('falls back to defaults for unknown sort and status values', async () => {
    vi.mocked(fetchJobs).mockResolvedValue({ data: list });
    vi.mocked(fetchJobCategories).mockResolvedValue({ error: 'nope' });

    const page = await AdminJobsPage({
      searchParams: Promise.resolve({ sort_by: 'description', is_active: 'maybe', page: '-2' }),
    });

    expect(fetchJobs).toHaveBeenCalledWith(
      expect.objectContaining({
        page: 1,
        isActive: undefined,
        sortBy: 'posted_at',
        sortOrder: 'desc',
      })
    );
    expect(page.props.categories).toEqual([]);
    expect(page.props.filters).toMatchObject({ isActive: 'all', sortBy: 'posted_at' });
  });
});

describe('admin users page', () => {
  beforeEach(() => vi.clearAllMocks());

  it('passes the URL filters to the users request', async () => {
    vi.mocked(fetchUsers).mockResolvedValue({ data: list });
    const page = await AdminUsersPage({
      searchParams: Promise.resolve({ is_admin: 'true', search: 'ada', sort_by: 'email' }),
    });
    expect(fetchUsers).toHaveBeenCalledWith(
      expect.objectContaining({ isAdmin: true, search: 'ada', sortBy: 'email', sortOrder: 'desc' })
    );
    expect(page.props.users).toEqual({ data: list });
  });

  it('passes a failed load through for the page to explain', async () => {
    vi.mocked(fetchUsers).mockResolvedValue({ error: 'Failed to fetch users' });
    const page = await AdminUsersPage({ searchParams: Promise.resolve({ is_admin: 'nope' }) });
    expect(fetchUsers).toHaveBeenCalledWith(expect.objectContaining({ isAdmin: undefined }));
    expect(page.props.users.error).toBe('Failed to fetch users');
  });
});

describe('admin list pages without a backend token', () => {
  afterEach(cleanup);

  it.each([
    ['jobs', () => AdminJobsPage({ searchParams: Promise.resolve({}) })],
    ['users', () => AdminUsersPage({ searchParams: Promise.resolve({}) })],
  ])('the %s page asks to sign in again and calls nothing', async (_name, loadPage) => {
    vi.clearAllMocks();
    vi.mocked(getBackendToken).mockResolvedValueOnce({ ok: false, reason: 'missing' });
    renderElement(await loadPage());
    expect(screen.getByRole('alert')).toHaveTextContent('Please sign in again');
    expect(fetchJobs).not.toHaveBeenCalled();
    expect(fetchUsers).not.toHaveBeenCalled();
  });
});
