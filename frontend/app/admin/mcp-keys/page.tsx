import { getBackendToken } from '@/lib/auth.server';
import { fetchAdminData } from '@/lib/admin-api';
import { normalizeSearchParams, parsePageParam, type SearchParamValue } from '@/lib/search-params';
import { AdminMcpKeySchema, PaginatedResponseSchema } from '@/lib/schemas';
import McpKeysClient from './McpKeysClient';

const PAGE_SIZE = 20;
const STATUSES = new Set(['active', 'revoked', 'expired']);

export default async function AdminMcpKeysPage({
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
  const filters = {
    search: (params.search ?? '').trim(),
    status: params.status && STATUSES.has(params.status) ? params.status : '',
    page: parsePageParam(params.page),
  };
  const query = new URLSearchParams({ page: String(filters.page), page_size: String(PAGE_SIZE) });
  if (filters.search) query.set('search', filters.search);
  if (filters.status) query.set('status', filters.status);

  const keys = await fetchAdminData(
    `/admin/mcp-keys?${query.toString()}`,
    PaginatedResponseSchema(AdminMcpKeySchema)
  );

  return <McpKeysClient keys={keys} filters={filters} pageSize={PAGE_SIZE} />;
}
