import { getBackendToken } from '@/lib/auth.server';
import { fetchAdminData } from '@/lib/admin-api';
import { isUuid } from '@/lib/admin-utils';
import { normalizeSearchParams, parsePageParam, type SearchParamValue } from '@/lib/search-params';
import { AuditLogEntrySchema, AuditLogFacetsSchema, PaginatedResponseSchema } from '@/lib/schemas';
import AuditLogClient from './AuditLogClient';
import type { AuditFilters } from './types';

const PAGE_SIZE = 50;
const ISO_DAY = /^\d{4}-\d{2}-\d{2}$/;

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
  // Facets only vet the action and target type in the URL, so fetch both at
  // once assuming the URL is valid; refetch in the rare case it wasn't.
  const assumed = auditFilters(params, null);
  const [facets, assumedEntries] = await Promise.all([
    fetchAdminData('/admin/audit-logs/facets', AuditLogFacetsSchema),
    fetchAuditEntries(assumed),
  ]);
  const filters = auditFilters(params, facets ?? { actions: [], target_types: [] });
  const entries =
    auditQuery(filters) === auditQuery(assumed) ? assumedEntries : await fetchAuditEntries(filters);

  return (
    <AuditLogClient entries={entries} facets={facets} filters={filters} pageSize={PAGE_SIZE} />
  );
}

type Params = ReturnType<typeof normalizeSearchParams>;

/** URL params to filters; with `facets` null, action and target type go unchecked. */
function auditFilters(
  params: Params,
  facets: { actions: string[]; target_types: string[] } | null
): AuditFilters {
  const known = (value: string | undefined, options: string[] | undefined) =>
    value && (!options || options.includes(value)) ? value : '';
  return {
    action: known(params.action, facets?.actions),
    targetType: known(params.target_type, facets?.target_types),
    actor: (params.actor ?? '').trim(),
    targetId: params.target_id && isUuid(params.target_id) ? params.target_id : '',
    dateFrom: params.date_from && ISO_DAY.test(params.date_from) ? params.date_from : '',
    dateTo: params.date_to && ISO_DAY.test(params.date_to) ? params.date_to : '',
    page: parsePageParam(params.page),
  };
}

function auditQuery(filters: AuditFilters): string {
  const query = new URLSearchParams({ page: String(filters.page), page_size: String(PAGE_SIZE) });
  if (filters.action) query.set('action', filters.action);
  if (filters.targetType) query.set('target_type', filters.targetType);
  if (filters.actor) query.set('actor', filters.actor);
  if (filters.targetId) query.set('target_id', filters.targetId);
  if (filters.dateFrom) query.set('date_from', filters.dateFrom);
  if (filters.dateTo) query.set('date_to', filters.dateTo);
  return query.toString();
}

function fetchAuditEntries(filters: AuditFilters) {
  return fetchAdminData(
    `/admin/audit-logs?${auditQuery(filters)}`,
    PaginatedResponseSchema(AuditLogEntrySchema)
  );
}
