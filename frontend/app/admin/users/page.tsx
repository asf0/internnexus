import { fetchUsers } from '@/app/actions/admin';
import { getBackendToken } from '@/lib/auth.server';
import { normalizeSearchParams, parsePageParam, type SearchParamValue } from '@/lib/search-params';
import UsersClient, { type UsersFilters } from './UsersClient';

const PAGE_SIZE = 20;
const SORT_KEYS = new Set(['created_at', 'email', 'name']);

export default async function AdminUsersPage({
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
  const isAdmin =
    params.is_admin === 'true' || params.is_admin === 'false' ? params.is_admin : 'all';
  const filters: UsersFilters = {
    page: parsePageParam(params.page),
    search: params.search ?? '',
    isAdmin,
    sortBy: params.sort_by && SORT_KEYS.has(params.sort_by) ? params.sort_by : 'created_at',
    sortOrder: params.sort_order === 'asc' ? 'asc' : 'desc',
  };

  const users = await fetchUsers({
    page: filters.page,
    pageSize: PAGE_SIZE,
    search: filters.search,
    isAdmin: isAdmin === 'all' ? undefined : isAdmin === 'true',
    sortBy: filters.sortBy,
    sortOrder: filters.sortOrder,
  });

  return <UsersClient users={users} filters={filters} pageSize={PAGE_SIZE} />;
}
