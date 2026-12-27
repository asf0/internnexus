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
  // Stats only vet the source in the URL, so fetch both at once assuming it is
  // valid; refetch in the rare case it wasn't.
  const assumed = boardsFilters(params, null);
  const [stats, assumedBoards] = await Promise.all([
    fetchAdminData('/admin/boards/stats', BoardStatsSchema),
    fetchBoards(assumed),
  ]);
  const filters = boardsFilters(
    params,
    stats ? stats.sources.map((source) => source.source) : null
  );
  const boards =
    boardsQuery(filters) === boardsQuery(assumed) ? assumedBoards : await fetchBoards(filters);

  return <BoardsClient stats={stats} boards={boards} filters={filters} pageSize={PAGE_SIZE} />;
}

type Params = ReturnType<typeof normalizeSearchParams>;

/**
 * URL params to filters. Only values the backend accepts survive; anything
 * else falls back to the default. With `knownSources` null the source goes
 * unchecked.
 */
function boardsFilters(params: Params, knownSources: string[] | null): BoardsFilters {
  return {
    search: (params.search ?? '').trim(),
    source:
      params.source && (!knownSources || knownSources.includes(params.source)) ? params.source : '',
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
}

function boardsQuery(filters: BoardsFilters): string {
  const query = new URLSearchParams({
    page: String(filters.page),
    page_size: String(PAGE_SIZE),
    sort_by: filters.sortBy,
    sort_order: filters.sortOrder,
  });
  if (filters.search) query.set('search', filters.search);
  if (filters.source) query.set('source', filters.source);
  if (filters.minDays) query.set('min_days_unverified', filters.minDays);
  return query.toString();
}

function fetchBoards(filters: BoardsFilters) {
  return fetchAdminData(
    `/admin/boards?${boardsQuery(filters)}`,
    PaginatedResponseSchema(AdminBoardSchema)
  );
}
