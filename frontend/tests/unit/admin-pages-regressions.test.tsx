import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  refresh: vi.fn(),
  push: vi.fn(),
  replace: vi.fn(),
  searchParams: '',
  fetchAdminData: vi.fn(),
  getBackendToken: vi.fn(),
  bulkJobAction: vi.fn(),
  exportUsers: vi.fn(),
}));

vi.mock('next/navigation', () => ({
  useRouter: () => ({ refresh: mocks.refresh, push: mocks.push, replace: mocks.replace }),
  useSearchParams: () => new URLSearchParams(mocks.searchParams),
}));
vi.mock('@/lib/admin-api', () => ({
  fetchAdminData: (...args: unknown[]) => mocks.fetchAdminData(...args),
}));
vi.mock('@/lib/auth.server', () => ({
  getBackendToken: () => mocks.getBackendToken(),
}));
vi.mock('@/app/actions/admin', () => ({
  bulkJobAction: (...args: unknown[]) => mocks.bulkJobAction(...args),
  exportUsers: (...args: unknown[]) => mocks.exportUsers(...args),
  createJob: vi.fn(),
  triggerPipelineRun: vi.fn(),
}));

import { AdminToastProvider } from '@/components/admin/ui';
import AuditLogClient from '@/app/admin/audit-log/AuditLogClient';
import AdminAuditLogPage from '@/app/admin/audit-log/page';
import AdminBoardsPage from '@/app/admin/boards/page';
import BoardsClient from '@/app/admin/boards/BoardsClient';
import { ClicksClient } from '@/app/admin/clicks/ClicksClient';
import AdminClicksPage from '@/app/admin/clicks/page';
import JobsClient from '@/app/admin/jobs/JobsClient';
import PipelineRunsClient from '@/app/admin/pipeline/PipelineRunsClient';
import UsersClient from '@/app/admin/users/UsersClient';

beforeEach(() => {
  mocks.refresh.mockReset();
  mocks.push.mockReset();
  mocks.replace.mockReset();
  mocks.searchParams = '';
  mocks.fetchAdminData.mockReset();
  mocks.getBackendToken.mockReset().mockResolvedValue({ ok: true, token: 'tok' });
  mocks.bulkJobAction.mockReset();
  mocks.exportUsers.mockReset();
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe('Audit log regressions (B-0063, B-0064)', () => {
  it('uses JSON-serialized tooltip title for object metadata and keeps active filter options when facets are null', () => {
    render(
      <AuditLogClient
        entries={{
          items: [
            {
              id: 'a1',
              actor_user_id: 'u1',
              actor_email: 'admin@example.com',
              action: 'job.deactivate',
              target_type: 'job',
              target_id: 'j1',
              metadata: { diff: { active: false }, fields: ['title'] },
              created_at: '2026-12-01T00:00:00Z',
            },
          ],
          total: 1,
          page: 1,
          page_size: 50,
          total_pages: 1,
        }}
        facets={null}
        filters={{
          action: 'job.deactivate',
          targetType: 'job',
          actor: '',
          targetId: '',
          dateFrom: '',
          dateTo: '',
          page: 1,
        }}
        pageSize={50}
      />
    );

    fireEvent.click(screen.getByRole('button', { name: 'Show row details' }));
    const diffText = '{"active":false}';
    const cell = screen.getByText(diffText);
    expect(cell).toHaveAttribute('title', diffText);
    expect(screen.getByLabelText('Action')).toHaveValue('job.deactivate');
    expect(screen.getByLabelText('Target')).toHaveValue('job');
  });

  it('preserves active URL filters and avoids redundant refetch when audit facets fail', async () => {
    mocks.fetchAdminData
      .mockResolvedValueOnce(null)
      .mockResolvedValueOnce({ items: [], total: 0, page: 1, page_size: 50, total_pages: 0 });

    const page = await AdminAuditLogPage({
      searchParams: Promise.resolve({ action: 'job.deactivate', target_type: 'job' }),
    });

    expect(mocks.fetchAdminData).toHaveBeenCalledTimes(2);
    expect(page.props.filters).toMatchObject({ action: 'job.deactivate', targetType: 'job' });
  });
});

describe('Boards regressions (B-0065)', () => {
  it('preserves active source filter and avoids redundant refetch when board stats fail', async () => {
    mocks.fetchAdminData
      .mockResolvedValueOnce(null)
      .mockResolvedValueOnce({ items: [], total: 0, page: 1, page_size: 50, total_pages: 0 });

    const page = await AdminBoardsPage({
      searchParams: Promise.resolve({ source: 'greenhouse' }),
    });

    expect(mocks.fetchAdminData).toHaveBeenCalledTimes(2);
    expect(page.props.filters).toMatchObject({ source: 'greenhouse' });

    render(
      <BoardsClient
        stats={null}
        boards={{ items: [], total: 0, page: 1, page_size: 50, total_pages: 0 }}
        filters={page.props.filters}
        pageSize={50}
      />
    );
    expect(screen.getByLabelText('Source')).toHaveValue('greenhouse');
  });
});

describe('Clicks regressions (B-0066, B-0067, B-0068)', () => {
  const baseStats = {
    total_clicks: 1200,
    clicks_today: 10,
    clicks_this_week: 50,
    clicks_this_month: 200,
    authenticated_clicks_total: 600,
    anonymous_clicks_total: 600,
    unique_users_total: 20,
    unique_jobs_total: 30,
    clicks_last_24h: 10,
    avg_clicks_per_day_30d: 40,
    top_sources: [{ value: 'site', click_count: 1200 }],
    top_mediums: [],
    top_campaigns: [],
    clicks_by_hour_today: [],
    daily_breakdown_14d: [],
    top_jobs: [{ job_id: 'j1', title: 'Intern', company: 'Acme', click_count: 1200 }],
  };

  it('shows a load-error alert when recentClicks is null instead of "No recent clicks"', () => {
    render(
      <ClicksClient clickStats={baseStats} clicksByDay={[]} recentClicks={null} clicksByUser={[]} />
    );

    expect(screen.getByRole('alert')).toHaveTextContent('Recent clicks could not be loaded.');
    expect(screen.queryByText('No recent clicks')).not.toBeInTheDocument();
  });

  it('shows a load-error alert when clicksByUser is null and fetches clicksByUser server-side', async () => {
    render(
      <ClicksClient
        clickStats={baseStats}
        clicksByDay={[]}
        recentClicks={{ items: [], total: 0, page: 1, page_size: 50, total_pages: 0 }}
        clicksByUser={null}
      />
    );

    expect(screen.getByRole('alert')).toHaveTextContent('User click data could not be loaded.');

    mocks.fetchAdminData
      .mockResolvedValueOnce(baseStats)
      .mockResolvedValueOnce([])
      .mockResolvedValueOnce({ items: [], total: 0, page: 1, page_size: 50, total_pages: 0 })
      .mockResolvedValueOnce([{ user_id: 'u1', email: 'a@b.com', name: 'A', click_count: 3 }]);

    const page = await AdminClicksPage();
    expect(mocks.fetchAdminData).toHaveBeenCalledWith(
      '/admin/clicks/by-user?limit=20',
      expect.anything()
    );
    expect(page.props.clicksByUser).toEqual([
      { user_id: 'u1', email: 'a@b.com', name: 'A', click_count: 3 },
    ]);
  });
});

describe('JobsClient bulk selection reset (B-0069)', () => {
  it('clears selectedRowKeys when filters or page change', () => {
    const jobItem = {
      id: 'job-1',
      source: 'greenhouse',
      title: 'SWE Intern',
      company: 'Acme',
      location: 'Remote',
      city: null,
      state: null,
      country: null,
      apply_url: 'https://example.com',
      description_html: '',
      description_truncated: false,
      job_category: null,
      job_type: null,
      work_mode: null,
      posted_at: null,
      is_active: true,
      click_count: 1500,
      created_at: null,
    };
    const baseFilters = {
      page: 1,
      search: '',
      company: '',
      category: '',
      isActive: 'all',
      jobType: '',
      workMode: '',
      sortBy: 'posted_at',
      sortOrder: 'desc' as const,
    };
    const jobsPayload = {
      data: { items: [jobItem], total: 40, page: 1, page_size: 20, total_pages: 2 },
    };

    const { rerender } = render(
      <AdminToastProvider>
        <JobsClient jobs={jobsPayload} categories={[]} filters={baseFilters} pageSize={20} />
      </AdminToastProvider>
    );

    const checkboxes = screen.getAllByRole('checkbox');
    fireEvent.click(checkboxes[1]);
    expect(screen.getByText('item selected')).toBeInTheDocument();

    mocks.searchParams = 'page=2';
    rerender(
      <AdminToastProvider>
        <JobsClient
          jobs={jobsPayload}
          categories={[]}
          filters={{ ...baseFilters, page: 2 }}
          pageSize={20}
        />
      </AdminToastProvider>
    );

    expect(screen.queryByText('item selected')).not.toBeInTheDocument();
  });
});

describe('PipelineRunsClient auto-refresh for running commands (B-0074)', () => {
  it('keeps auto-refresh and active status banner active while a command is running', () => {
    vi.useFakeTimers();
    render(
      <AdminToastProvider>
        <PipelineRunsClient
          pipelineStats={{
            total_runs: 1,
            completed: 1,
            failed: 0,
            running: 0,
            last_success: null,
            last_failure: null,
          }}
          latestRun={null}
          pipelineRuns={{ items: [], total: 0, page: 1, page_size: 20, total_pages: 0 }}
          commands={[
            {
              id: 'cmd-1',
              status: 'running',
              step: null,
              dry_run: true,
              process_all: false,
              test_mode: false,
              limit: null,
              requested_by: 'u1',
              requested_by_email: 'admin@example.com',
              run_id: null,
              error_message: null,
              result: null,
              created_at: '2026-12-01T00:00:00Z',
              started_at: '2026-12-01T00:01:00Z',
              completed_at: null,
            },
          ]}
          statusFilter=""
          currentPage={1}
        />
      </AdminToastProvider>
    );

    expect(screen.getByRole('status')).toHaveTextContent(/refreshes every 15 seconds/i);
    act(() => {
      vi.advanceTimersByTime(15_000);
    });
    expect(mocks.refresh).toHaveBeenCalledTimes(1);
  });
});

describe('UsersClient handleExport rejection recovery (B-0075)', () => {
  it('resets exporting state and displays error toast when exportUsers rejects', async () => {
    mocks.exportUsers.mockRejectedValueOnce(new Error('504 Gateway Timeout'));

    render(
      <AdminToastProvider>
        <UsersClient
          users={{ data: { items: [], total: 0, page: 1, page_size: 20, total_pages: 0 } }}
          filters={{ page: 1, search: '', isAdmin: 'all', sortBy: 'created_at', sortOrder: 'desc' }}
          pageSize={20}
        />
      </AdminToastProvider>
    );

    const exportBtn = screen.getByRole('button', { name: /Export CSV/i });
    fireEvent.click(exportBtn);

    expect(await screen.findByText('Failed to export users')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Export CSV/i })).toBeEnabled();
  });
});
