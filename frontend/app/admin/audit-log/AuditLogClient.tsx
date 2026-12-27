'use client';

import Link from 'next/link';
import { PageHeader } from '@/components/ui';
import {
  AdminCard,
  AdminTable,
  AdminTag,
  AdminTime,
  FilterDate,
  FilterForm,
  FilterSelect,
  FilterText,
  type AdminColumn,
} from '@/components/admin/ui';
import type { AuditLogEntry, AuditLogFacets, PaginatedResponse } from '@/app/actions/admin';
import { humanize } from '@/lib/admin-utils';
import type { AuditFilters } from './types';

interface AuditLogClientProps {
  readonly entries: PaginatedResponse<AuditLogEntry> | null;
  readonly facets: AuditLogFacets | null;
  readonly filters: AuditFilters;
  readonly pageSize: number;
}

/** Destructive and access-changing actions stand out in the log. */
const ACTION_COLORS: Record<string, string> = {
  'user.hard_delete': 'error',
  'job.hard_delete': 'error',
  'user.deactivate': 'orange',
  'job.deactivate': 'orange',
  'mcp_key.revoke': 'orange',
  'admin.grant': 'gold',
  'admin.revoke': 'gold',
  'maintenance.enable': 'orange',
};

/** "pipeline_command.create" → "Pipeline command: create". */
function actionLabel(action: string): string {
  const [subject, ...rest] = action.split('.');
  if (rest.length === 0) return humanize(action);
  return `${humanize(subject)}: ${rest.join(' ').replaceAll('_', ' ')}`;
}

function targetHref(entry: AuditLogEntry): string | null {
  if (!entry.target_id) return null;
  switch (entry.target_type) {
    case 'user':
      return `/admin/users/${entry.target_id}`;
    case 'job':
      return `/admin/jobs/${entry.target_id}`;
    case 'pipeline_command':
      return '/admin/pipeline';
    case 'mcp_key':
      return '/admin/mcp-keys';
    default:
      return null;
  }
}

function auditUrl(filters: AuditFilters, changes: Partial<AuditFilters>): string {
  const next = { ...filters, ...changes };
  const params = new URLSearchParams();
  if (next.action) params.set('action', next.action);
  if (next.targetType) params.set('target_type', next.targetType);
  if (next.actor) params.set('actor', next.actor);
  if (next.targetId) params.set('target_id', next.targetId);
  if (next.dateFrom) params.set('date_from', next.dateFrom);
  if (next.dateTo) params.set('date_to', next.dateTo);
  if (next.page > 1) params.set('page', String(next.page));
  const query = params.toString();
  return query ? `/admin/audit-log?${query}` : '/admin/audit-log';
}

function MetadataList({ metadata }: { readonly metadata: Record<string, unknown> }) {
  const entries = Object.entries(metadata).filter(
    ([, value]) => value !== null && value !== undefined && value !== ''
  );
  if (entries.length === 0) return <span className="text-foreground-muted">—</span>;
  return (
    <dl className="space-y-0.5 text-xs">
      {entries.map(([key, value]) => {
        const formatted = typeof value === 'object' ? JSON.stringify(value) : String(value);
        return (
          <div key={key} className="flex min-w-0 gap-1.5">
            <dt className="text-foreground-muted shrink-0">{humanize(key)}:</dt>
            <dd className="text-foreground-secondary truncate" title={formatted}>
              {formatted}
            </dd>
          </div>
        );
      })}
    </dl>
  );
}

export default function AuditLogClient({
  entries,
  facets,
  filters,
  pageSize,
}: AuditLogClientProps) {
  const columns: AdminColumn<AuditLogEntry>[] = [
    {
      title: 'When',
      dataIndex: 'created_at',
      key: 'created_at',
      width: 210,
      priority: 'secondary',
      render: (value: string) => <AdminTime value={value} />,
    },
    {
      title: 'Who',
      dataIndex: 'actor_email',
      key: 'actor_email',
      width: 220,
      ellipsis: true,
      priority: 'secondary',
      render: (email: string | null) =>
        email ? (
          <Link
            href={auditUrl(filters, { actor: email, page: 1 })}
            className="text-foreground hover:text-accent-text hover:underline"
            title={`Show everything ${email} did`}
          >
            {email}
          </Link>
        ) : (
          <span className="text-foreground-muted">System or deleted user</span>
        ),
    },
    {
      title: 'Action',
      dataIndex: 'action',
      key: 'action',
      width: 220,
      priority: 'primary',
      render: (action: string) => (
        <AdminTag color={ACTION_COLORS[action] ?? 'default'}>{actionLabel(action)}</AdminTag>
      ),
    },
    {
      title: 'Target',
      key: 'target',
      width: 200,
      priority: 'detail',
      render: (_: unknown, entry: AuditLogEntry) => {
        const href = targetHref(entry);
        const label = humanize(entry.target_type);
        return (
          <div className="min-w-0">
            {href ? (
              <Link href={href} className="text-accent-text hover:underline">
                {label}
              </Link>
            ) : (
              <span className="text-foreground">{label}</span>
            )}
            {entry.target_id && (
              <Link
                href={auditUrl(filters, { targetId: entry.target_id, page: 1 })}
                className="text-foreground-muted hover:text-foreground block truncate text-xs"
                title="Show all entries for this target"
              >
                {entry.target_id}
              </Link>
            )}
          </div>
        );
      },
    },
    {
      title: 'Details',
      dataIndex: 'metadata',
      key: 'metadata',
      priority: 'detail',
      render: (metadata: Record<string, unknown>) => <MetadataList metadata={metadata} />,
    },
  ];

  const actionValues = facets?.actions ?? [];
  const actionOptions = [
    { value: '', label: 'All actions' },
    ...actionValues.map((action) => ({ value: action, label: actionLabel(action) })),
    ...(filters.action && !actionValues.includes(filters.action)
      ? [{ value: filters.action, label: actionLabel(filters.action) }]
      : []),
  ];
  const targetValues = facets?.target_types ?? [];
  const targetOptions = [
    { value: '', label: 'All targets' },
    ...targetValues.map((type) => ({ value: type, label: humanize(type) })),
    ...(filters.targetType && !targetValues.includes(filters.targetType)
      ? [{ value: filters.targetType, label: humanize(filters.targetType) }]
      : []),
  ];
  const filtered = Boolean(
    filters.action ||
    filters.targetType ||
    filters.actor ||
    filters.targetId ||
    filters.dateFrom ||
    filters.dateTo
  );

  return (
    <div className="space-y-6">
      <PageHeader
        title="Audit log"
        description="Every change made from this panel or the admin CLI, newest first."
      />

      <AdminCard flush>
        <div className="border-border border-b px-5 py-4">
          <FilterForm
            action="/admin/audit-log"
            active={filtered}
            preserve={{ target_id: filters.targetId || undefined }}
          >
            <FilterText
              name="actor"
              label="Who"
              defaultValue={filters.actor}
              placeholder="Admin email"
              search
              className="w-56"
            />
            <FilterSelect
              name="action"
              label="Action"
              defaultValue={filters.action}
              options={actionOptions}
              className="w-56"
            />
            <FilterSelect
              name="target_type"
              label="Target"
              defaultValue={filters.targetType}
              options={targetOptions}
            />
            <FilterDate name="date_from" label="From (UTC day)" defaultValue={filters.dateFrom} />
            <FilterDate name="date_to" label="To (UTC day)" defaultValue={filters.dateTo} />
          </FilterForm>
          {filters.targetId && (
            <p className="text-foreground-secondary mt-3 text-sm">
              Showing entries for target{' '}
              <span className="text-foreground font-medium">{filters.targetId}</span>.{' '}
              <Link
                href={auditUrl(filters, { targetId: '', page: 1 })}
                className="text-accent-text hover:underline"
              >
                Show all targets
              </Link>
            </p>
          )}
        </div>

        {entries ? (
          <AdminTable
            dataSource={entries.items}
            columns={columns}
            rowKey="id"
            size="small"
            bordered={false}
            pagination={{
              current: filters.page,
              pageSize,
              total: entries.total,
              buildPageUrl: (page) => auditUrl(filters, { page }),
            }}
            emptyText={
              filtered ? 'No entries match these filters.' : 'No admin actions recorded yet.'
            }
          />
        ) : (
          <p role="alert" className="text-danger-text px-5 py-4 text-sm">
            The audit log could not be loaded. Reset the filters and try again.
          </p>
        )}
      </AdminCard>
    </div>
  );
}
