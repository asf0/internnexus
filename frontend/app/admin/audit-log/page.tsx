import { getBackendToken } from '@/lib/auth.server';
import { fetchAdminData } from '@/lib/admin-api';
import { normalizeSearchParams, parsePageParam, type SearchParamValue } from '@/lib/search-params';
import { AuditLogEntrySchema, AuditLogFacetsSchema, PaginatedResponseSchema } from '@/lib/schemas';
import AuditLogClient from './AuditLogClient';
import type { AuditFilters } from './types';

const PAGE_SIZE = 50;
const ISO_DAY = /^\d{4}-\d{2}-\d{2}$/;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export default async function AdminAuditLogPage({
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
  const facets = await fetchAdminData('/admin/audit-logs/facets', AuditLogFacetsSchema);

  const filters: AuditFilters = {
    action: params.action && facets?.actions.includes(params.action) ? params.action : '',
    targetType:
      params.target_type && facets?.target_types.includes(params.target_type)
        ? params.target_type
        : '',
    actor: (params.actor ?? '').trim(),
    targetId: params.target_id && UUID.test(params.target_id) ? params.target_id : '',
    dateFrom: params.date_from && ISO_DAY.test(params.date_from) ? params.date_from : '',
    dateTo: params.date_to && ISO_DAY.test(params.date_to) ? params.date_to : '',
    page: parsePageParam(params.page),
  };

  const query = new URLSearchParams({ page: String(filters.page), page_size: String(PAGE_SIZE) });
  if (filters.action) query.set('action', filters.action);
  if (filters.targetType) query.set('target_type', filters.targetType);
  if (filters.actor) query.set('actor', filters.actor);
  if (filters.targetId) query.set('target_id', filters.targetId);
  if (filters.dateFrom) query.set('date_from', filters.dateFrom);
  if (filters.dateTo) query.set('date_to', filters.dateTo);

  const entries = await fetchAdminData(
    `/admin/audit-logs?${query.toString()}`,
    PaginatedResponseSchema(AuditLogEntrySchema)
  );

  return (
    <AuditLogClient entries={entries} facets={facets} filters={filters} pageSize={PAGE_SIZE} />
  );
}
