import { getBackendToken } from '@/lib/auth.server';
import { fetchAdminData } from '@/lib/admin-api';
import { normalizeSearchParams, parsePageParam, type SearchParamValue } from '@/lib/search-params';
import { AdminBoardSchema, BoardStatsSchema, PaginatedResponseSchema } from '@/lib/schemas';
import BoardsClient from './BoardsClient';
import { BOARD_SORT_KEYS, UNVERIFIED_OPTIONS, type BoardsFilters } from './constants';

const PAGE_SIZE = 50;

export default async function AdminBoardsPage({
  searchParams,
}: {
  readonly searchParams: Promise<Record<string, SearchParamValue>>;
}) {
  const tokenResult = await getBackendToken();
  if (!tokenResult.ok) {
    return (
      <div className="border-border text-foreground-secondary rounded border p-4 text-sm">
        Admin token unavailable. Please sign in again.
      </div>
    );
  }

  const params = normalizeSearchParams(await searchParams);
  const stats = await fetchAdminData('/admin/boards/stats', BoardStatsSchema);
  const knownSources = new Set(stats?.sources.map((source) => source.source) ?? []);

  // Only pass values the backend accepts; anything else falls back to the default.
  const filters: BoardsFilters = {
    search: (params.search ?? '').trim(),
    source: params.source && knownSources.has(params.source) ? params.source : '',
    minDays: UNVERIFIED_OPTIONS.some((option) => option.value === params.min_days)
      ? (params.min_days ?? '')
      : '',
    sortBy:
      params.sort_by && BOARD_SORT_KEYS.includes(params.sort_by)
        ? params.sort_by
        : 'last_verified_at',
    sortOrder: params.sort_order === 'desc' ? 'desc' : 'asc',
    page: parsePageParam(params.page),
  };

  const query = new URLSearchParams({
    page: String(filters.page),
    page_size: String(PAGE_SIZE),
    sort_by: filters.sortBy,
    sort_order: filters.sortOrder,
  });
  if (filters.search) query.set('search', filters.search);
  if (filters.source) query.set('source', filters.source);
  if (filters.minDays) query.set('min_days_unverified', filters.minDays);

  const boards = await fetchAdminData(
    `/admin/boards?${query.toString()}`,
    PaginatedResponseSchema(AdminBoardSchema)
  );

  return <BoardsClient stats={stats} boards={boards} filters={filters} pageSize={PAGE_SIZE} />;
}
