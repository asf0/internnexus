'use client';

import Link from 'next/link';
import { PageHeader } from '@/components/ui';
import { KpiTile } from '@/components/admin/KpiTile';
import { DailyBarChart } from '@/components/admin/charts/DailyBarChart';
import {
  AdminCard,
  AdminTable,
  AdminTag,
  AdminTime,
  FilterDate,
  FilterForm,
  FilterSelect,
} from '@/components/admin/ui';
import type { AdminColumn } from '@/components/admin/ui';
import type {
  McpDailyUsage,
  McpToolUsage,
  McpUsageEvent,
  McpUsageEventsResponse,
  McpUsageStats,
} from './types';

interface McpUsageClientProps {
  readonly stats: McpUsageStats;
  readonly tools: McpToolUsage[] | null;
  readonly daily: McpDailyUsage[] | null;
  readonly events: McpUsageEventsResponse | null;
  readonly filters: {
    readonly tool: string;
    readonly status: string;
    readonly dateFrom: string;
    readonly dateTo: string;
    readonly page: number;
  };
}

const formatDuration = (value: number) =>
  `${value.toLocaleString('en-US', { maximumFractionDigits: 1 })} ms`;
const formatRate = (value: number) =>
  `${value.toLocaleString('en-US', { maximumFractionDigits: 1 })}%`;

export default function McpUsageClient({
  stats,
  tools,
  daily,
  events,
  filters,
}: McpUsageClientProps) {
  const toolColumns: AdminColumn<McpToolUsage>[] = [
    {
      title: 'Tool',
      dataIndex: 'tool_name',
      key: 'tool_name',
      priority: 'primary',
      mobileLabel: 'Tool',
      render: (value) => <code>{value}</code>,
    },
    {
      title: 'Calls',
      dataIndex: 'total_calls',
      key: 'total_calls',
      align: 'right',
      render: (value: number) => (
        <span className="tabular-nums">{value.toLocaleString('en-US')}</span>
      ),
      priority: 'secondary',
    },
    {
      title: 'Succeeded',
      dataIndex: 'successful_calls',
      key: 'successful_calls',
      align: 'right',
      render: (value: number) => (
        <span className="tabular-nums">{value.toLocaleString('en-US')}</span>
      ),
      priority: 'detail',
    },
    {
      title: 'Failed',
      dataIndex: 'failed_calls',
      key: 'failed_calls',
      align: 'right',
      render: (value: number) => (
        <span className="tabular-nums">{value.toLocaleString('en-US')}</span>
      ),
      priority: 'detail',
    },
    {
      title: 'Success rate',
      dataIndex: 'success_rate',
      key: 'success_rate',
      align: 'right',
      priority: 'secondary',
      render: formatRate,
    },
    {
      title: 'Avg duration',
      dataIndex: 'average_duration_ms',
      key: 'average_duration_ms',
      align: 'right',
      priority: 'detail',
      render: formatDuration,
    },
    {
      title: 'Avg results',
      dataIndex: 'average_result_count',
      key: 'average_result_count',
      align: 'right',
      priority: 'detail',
      render: (value: number | null) => (value == null ? '—' : value.toFixed(1)),
    },
  ];

  const eventColumns: AdminColumn<McpUsageEvent>[] = [
    {
      title: 'Time',
      dataIndex: 'called_at',
      key: 'called_at',
      width: 180,
      priority: 'secondary',
      render: (value: string) => <AdminTime value={value} />,
    },
    {
      title: 'Tool',
      dataIndex: 'tool_name',
      key: 'tool_name',
      priority: 'primary',
      render: (value) => <code>{value}</code>,
    },
    {
      title: 'Status',
      dataIndex: 'success',
      key: 'success',
      priority: 'secondary',
      render: (success: boolean) => (
        <AdminTag color={success ? 'success' : 'error'}>{success ? 'SUCCESS' : 'FAILED'}</AdminTag>
      ),
    },
    {
      title: 'Duration',
      dataIndex: 'duration_ms',
      key: 'duration_ms',
      align: 'right',
      priority: 'detail',
      render: formatDuration,
    },
    {
      title: 'Results',
      dataIndex: 'result_count',
      key: 'result_count',
      align: 'right',
      priority: 'detail',
      render: (value) => value ?? '—',
    },
    {
      title: 'User',
      dataIndex: 'user_email',
      key: 'user',
      ellipsis: true,
      priority: 'detail',
      render: (_value, event) =>
        event.user_id ? (
          <Link href={`/admin/users/${event.user_id}`} className="text-accent-text hover:underline">
            {event.user_email || event.user_id}
          </Link>
        ) : (
          <span className="text-foreground-muted">Deleted user</span>
        ),
    },
    {
      title: 'Key',
      dataIndex: 'mcp_key_name',
      key: 'key',
      ellipsis: true,
      priority: 'detail',
      render: (_value, event) =>
        event.mcp_key_id ? (
          <span title={event.mcp_key_prefix ? `${event.mcp_key_prefix}…` : undefined}>
            {event.mcp_key_name || event.mcp_key_prefix || event.mcp_key_id}
          </span>
        ) : (
          <span className="text-foreground-muted">Deleted key</span>
        ),
    },
    {
      title: 'Context',
      key: 'context',
      ellipsis: true,
      priority: 'detail',
      render: (_value, event) =>
        event.error_category ||
        (event.job_id
          ? `Job ${event.job_id}`
          : Object.keys(event.metadata || {}).length > 0
            ? JSON.stringify(event.metadata)
            : '—'),
    },
  ];

  const buildEventsUrl = (page: number) => {
    const params = new URLSearchParams();
    if (filters.tool) params.set('tool', filters.tool);
    if (filters.status) params.set('status', filters.status);
    if (filters.dateFrom) params.set('date_from', filters.dateFrom);
    if (filters.dateTo) params.set('date_to', filters.dateTo);
    if (page > 1) params.set('page', String(page));
    const query = params.toString();
    const suffix = query ? `?${query}` : '';
    return `/admin/agent-usage${suffix}`;
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="MCP usage"
        description="How AI agents use the site's tools, and how reliably they work."
      />

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <KpiTile
          title="Calls today"
          value={stats.calls_today}
          trend={daily?.slice(-14).map((day) => day.total_calls)}
          footer={
            <span className="text-foreground-muted text-xs">
              {stats.calls_this_week.toLocaleString('en-US')} this week,{' '}
              {stats.calls_this_month.toLocaleString('en-US')} this month
            </span>
          }
        />
        <KpiTile
          title="Success rate"
          value={formatRate(stats.success_rate)}
          footer={
            <span className="text-foreground-muted text-xs">
              Average call {formatDuration(stats.average_duration_ms)}
            </span>
          }
        />
        <KpiTile
          title="People using MCP"
          value={stats.unique_users}
          footer={
            <Link href="/admin/agent-keys" className="text-accent-text text-xs hover:underline">
              {stats.unique_keys.toLocaleString('en-US')} keys used
            </Link>
          }
        />
        <KpiTile
          title="Searches"
          value={stats.search_count}
          footer={
            <span className="text-foreground-muted text-xs">
              {stats.average_search_result_count.toFixed(1)} results on average
            </span>
          }
        />
      </div>

      <p className="text-foreground-muted text-sm">
        {stats.total_calls.toLocaleString('en-US')} calls recorded in total.
      </p>

      <div className="grid grid-cols-1 gap-6 2xl:grid-cols-2">
        <AdminCard title="Usage by tool" flush>
          {tools ? (
            <AdminTable
              bordered={false}
              dataSource={tools}
              columns={toolColumns}
              rowKey="tool_name"
              pagination={false}
              emptyText="No MCP calls recorded"
              size="small"
            />
          ) : (
            <p role="alert" className="text-danger-text px-5 py-4 text-sm">
              Failed to load tool breakdown.
            </p>
          )}
        </AdminCard>
        <AdminCard title="Calls by day" description="Last 30 days, by UTC day">
          {daily ? (
            <DailyBarChart
              data={daily.map((day) => ({ date: day.date, value: day.total_calls }))}
              valueLabel="Calls"
              height={220}
            />
          ) : (
            <p role="alert" className="text-danger-text text-sm">
              Daily activity could not be loaded.
            </p>
          )}
        </AdminCard>
      </div>

      <AdminCard title="Recent events" flush>
        <div className="border-border border-b px-5 py-4">
          <FilterForm
            action="/admin/agent-usage"
            active={Boolean(filters.tool || filters.status || filters.dateFrom || filters.dateTo)}
          >
            <FilterSelect
              name="tool"
              label="Tool"
              defaultValue={filters.tool}
              options={[
                { value: '', label: 'All tools' },
                ...(tools ?? []).map((tool) => ({ value: tool.tool_name, label: tool.tool_name })),
                ...(filters.tool && !(tools ?? []).some((tool) => tool.tool_name === filters.tool)
                  ? [{ value: filters.tool, label: filters.tool }]
                  : []),
              ]}
              className="w-48"
            />
            <FilterSelect
              name="status"
              label="Result"
              defaultValue={filters.status}
              options={[
                { value: '', label: 'All results' },
                { value: 'success', label: 'Succeeded' },
                { value: 'failure', label: 'Failed' },
              ]}
              className="w-36"
            />
            <FilterDate name="date_from" label="From (UTC day)" defaultValue={filters.dateFrom} />
            <FilterDate name="date_to" label="To (UTC day)" defaultValue={filters.dateTo} />
          </FilterForm>
        </div>
        {events ? (
          <AdminTable
            bordered={false}
            dataSource={events.items}
            columns={eventColumns}
            rowKey="id"
            pagination={
              events.total_pages > 1
                ? {
                    current: events.page,
                    pageSize: events.page_size,
                    total: events.total,
                    buildPageUrl: buildEventsUrl,
                  }
                : false
            }
            emptyText="No MCP events match these filters"
            size="small"
          />
        ) : (
          <p role="alert" className="text-danger-text px-5 py-4 text-sm">
            Failed to load recent MCP events.
          </p>
        )}
      </AdminCard>
    </div>
  );
}
