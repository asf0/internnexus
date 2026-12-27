import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/lib/auth.server', () => ({
  getBackendToken: vi.fn(async () => ({ ok: true, token: 't' })),
}));
vi.mock('@/lib/admin-api', () => ({ fetchAdminData: vi.fn() }));

import { fetchAdminData } from '@/lib/admin-api';
import AdminAuditLogPage from '@/app/admin/audit-log/page';
import AdminBoardsPage from '@/app/admin/boards/page';

const list = { items: [], total: 0, page: 1, page_size: 50, total_pages: 0 };

/** Answers by path; records each call and how many were in flight at once. */
function stubBackend(summaryPath: string, summary: unknown) {
  let inFlight = 0;
  let maxInFlight = 0;
  vi.mocked(fetchAdminData).mockImplementation(async (path: string) => {
    inFlight += 1;
    maxInFlight = Math.max(maxInFlight, inFlight);
    await new Promise((resolve) => setTimeout(resolve, 5));
    inFlight -= 1;
    return path === summaryPath ? summary : list;
  });
  const paths = () => vi.mocked(fetchAdminData).mock.calls.map(([path]) => path);
  return { paths, maxInFlight: () => maxInFlight };
}

const boardStats = { sources: [{ source: 'greenhouse' }] };
const facets = { actions: ['job.update'], target_types: ['job'] };

describe('admin boards page data loading', () => {
  beforeEach(() => vi.mocked(fetchAdminData).mockReset());

  it('loads stats and boards at the same time when the URL is valid', async () => {
    const backend = stubBackend('/admin/boards/stats', boardStats);
    const page = await AdminBoardsPage({
      searchParams: Promise.resolve({ source: 'greenhouse' }),
    });
    expect(backend.maxInFlight()).toBe(2);
    expect(backend.paths()).toHaveLength(2);
    expect(backend.paths()[1]).toContain('source=greenhouse');
    expect(page.props.filters.source).toBe('greenhouse');
  });

  it('refetches without a source the stats do not know', async () => {
    const backend = stubBackend('/admin/boards/stats', boardStats);
    const page = await AdminBoardsPage({ searchParams: Promise.resolve({ source: 'bogus' }) });
    expect(backend.paths()).toHaveLength(3);
    expect(backend.paths()[2]).not.toContain('source=');
    expect(page.props.filters.source).toBe('');
    expect(page.props.boards).toBe(list);
  });

  it('preserves the source filter without refetching when stats fail to load', async () => {
    const backend = stubBackend('/admin/boards/stats', null);
    const page = await AdminBoardsPage({
      searchParams: Promise.resolve({ source: 'greenhouse' }),
    });
    expect(backend.paths()).toHaveLength(2);
    expect(backend.paths()[1]).toContain('source=greenhouse');
    expect(page.props.filters.source).toBe('greenhouse');
  });

  it('makes exactly two calls when the URL has no filters', async () => {
    const backend = stubBackend('/admin/boards/stats', boardStats);
    await AdminBoardsPage({ searchParams: Promise.resolve({}) });
    expect(backend.paths()).toHaveLength(2);
  });
});

describe('admin audit log page data loading', () => {
  beforeEach(() => vi.mocked(fetchAdminData).mockReset());

  it('loads facets and entries at the same time when the URL is valid', async () => {
    const backend = stubBackend('/admin/audit-logs/facets', facets);
    const page = await AdminAuditLogPage({
      searchParams: Promise.resolve({ action: 'job.update', target_type: 'job' }),
    });
    expect(backend.maxInFlight()).toBe(2);
    expect(backend.paths()).toHaveLength(2);
    expect(page.props.filters).toMatchObject({ action: 'job.update', targetType: 'job' });
  });

  it('refetches without values the facets do not list', async () => {
    const backend = stubBackend('/admin/audit-logs/facets', facets);
    const page = await AdminAuditLogPage({
      searchParams: Promise.resolve({ action: 'bogus', target_type: 'job' }),
    });
    expect(backend.paths()).toHaveLength(3);
    expect(backend.paths()[2]).not.toContain('action=');
    expect(backend.paths()[2]).toContain('target_type=job');
    expect(page.props.filters).toMatchObject({ action: '', targetType: 'job' });
  });

  it('preserves active facet filters without refetching when facets fail to load', async () => {
    const backend = stubBackend('/admin/audit-logs/facets', null);
    const page = await AdminAuditLogPage({
      searchParams: Promise.resolve({ action: 'job.update', target_type: 'job', actor: 'a@b.c' }),
    });
    expect(backend.paths()).toHaveLength(2);
    expect(backend.paths()[1]).toContain('action=job.update');
    expect(backend.paths()[1]).toContain('target_type=job');
    expect(backend.paths()[1]).toContain('actor=');
    expect(page.props.filters).toMatchObject({
      action: 'job.update',
      targetType: 'job',
      actor: 'a@b.c',
    });
  });

  it('makes exactly two calls when the URL has no filters', async () => {
    const backend = stubBackend('/admin/audit-logs/facets', facets);
    await AdminAuditLogPage({ searchParams: Promise.resolve({}) });
    expect(backend.paths()).toHaveLength(2);
  });
});
