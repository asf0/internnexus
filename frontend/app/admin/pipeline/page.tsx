import { getBackendToken } from '@/lib/auth.server';
import { firstParam } from '@/lib/search-params';
import {
  PaginatedResponseSchema,
  PipelineCommandSchema,
  PipelineRunSchema,
  PipelineRunsListResponseSchema,
  PipelineStatsSchema,
} from '@/lib/schemas';
import { fetchAdminData } from '@/lib/admin-api';
import PipelineRunsClient from './PipelineRunsClient';

const RUN_STATUSES = new Set(['running', 'completed', 'failed']);

export default async function PipelineRunsPage({
  searchParams,
}: Readonly<{
  searchParams: Promise<{ status?: string | string[]; page?: string | string[] }>;
}>) {
  const tokenResult = await getBackendToken();
  if (!tokenResult.ok) {
    return (
      <div className="border-border text-foreground-secondary rounded border p-4 text-sm">
        Admin token unavailable. Please sign in again.
      </div>
    );
  }

  const params = await searchParams;
  const requestedStatus = firstParam(params.status) || '';
  const statusFilter = RUN_STATUSES.has(requestedStatus) ? requestedStatus : '';
  const currentPage = Math.max(1, Number.parseInt(firstParam(params.page) || '1', 10) || 1);
  const runsQuery = new URLSearchParams({ page: String(currentPage), page_size: '20' });
  if (statusFilter) runsQuery.set('status', statusFilter);

  const [pipelineStats, latestRun, pipelineRuns, commands] = await Promise.all([
    fetchAdminData('/admin/pipeline-runs/stats', PipelineStatsSchema),
    fetchAdminData('/admin/pipeline-runs/latest', PipelineRunSchema.nullable()),
    fetchAdminData(`/admin/pipeline-runs?${runsQuery.toString()}`, PipelineRunsListResponseSchema),
    fetchAdminData(
      '/admin/pipeline-commands?page=1&page_size=10',
      PaginatedResponseSchema(PipelineCommandSchema)
    ),
  ]);

  if (!pipelineStats) {
    return (
      <div
        role="alert"
        className="border-border text-foreground-secondary rounded border p-4 text-sm"
      >
        Pipeline data could not be loaded. Reload the page; if it keeps failing, check that the
        backend is up.
      </div>
    );
  }

  return (
    <PipelineRunsClient
      pipelineStats={pipelineStats}
      latestRun={latestRun}
      pipelineRuns={pipelineRuns}
      commands={commands?.items ?? null}
      statusFilter={statusFilter}
      currentPage={currentPage}
    />
  );
}
