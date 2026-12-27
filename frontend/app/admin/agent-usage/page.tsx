import { z } from 'zod';
import { AdminTokenUnavailable } from '@/components/admin/ui';
import { getBackendToken } from '@/lib/auth.server';
import { normalizeSearchParams, parsePageParam } from '@/lib/search-params';
import { fetchAdminData } from '@/lib/admin-api';
import {
  McpDailyUsageSchema,
  McpToolUsageSchema,
  McpUsageEventsResponseSchema,
  McpUsageStatsSchema,
} from '@/lib/schemas';
import McpUsageClient from './McpUsageClient';

type SearchParams = {
  readonly tool?: string | string[];
  readonly status?: string | string[];
  readonly date_from?: string | string[];
  readonly date_to?: string | string[];
  readonly page?: string | string[];
};

export default async function McpUsagePage({
  searchParams,
}: {
  readonly searchParams: Promise<SearchParams>;
}) {
  const tokenResult = await getBackendToken();
  if (!tokenResult.ok) return <AdminTokenUnavailable />;

  const params = normalizeSearchParams(await searchParams);
  const page = parsePageParam(params.page);
  const eventQuery = new URLSearchParams({ page: String(page), page_size: '50' });
  if (params.tool) eventQuery.set('tool', params.tool);
  if (params.status) eventQuery.set('status', params.status);
  if (params.date_from) eventQuery.set('date_from', params.date_from);
  if (params.date_to) eventQuery.set('date_to', params.date_to);

  const [stats, tools, daily, events] = await Promise.all([
    fetchAdminData('/admin/mcp-usage/stats', McpUsageStatsSchema),
    fetchAdminData('/admin/mcp-usage/tools', z.array(McpToolUsageSchema)),
    fetchAdminData('/admin/mcp-usage/daily?days=30', z.array(McpDailyUsageSchema)),
    fetchAdminData(
      `/admin/mcp-usage/events?${eventQuery.toString()}`,
      McpUsageEventsResponseSchema
    ),
  ]);

  if (!stats) {
    return (
      <div role="alert" className="rounded border border-red-800 p-4 text-sm text-red-300">
        Failed to load MCP usage analytics. Please try again.
      </div>
    );
  }

  return (
    <McpUsageClient
      stats={stats}
      tools={tools}
      daily={daily}
      events={events}
      filters={{
        tool: params.tool || '',
        status: params.status || '',
        dateFrom: params.date_from || '',
        dateTo: params.date_to || '',
        page,
      }}
    />
  );
}
