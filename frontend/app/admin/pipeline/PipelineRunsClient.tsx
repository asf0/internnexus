'use client';

import { useEffect, useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { Play, RefreshCw } from 'lucide-react';
import { Button, PageHeader } from '@/components/ui';
import { AdminCard, AdminTable, AdminTag, AdminTime, useAdminMessage } from '@/components/admin/ui';
import type { AdminColumn } from '@/components/admin/ui';
import type { PipelineCommand } from '@/app/actions/admin';
import { formatDuration, getStatusColor } from '@/lib/admin-utils';
import { stepLabel } from '@/lib/pipeline-results';
import RunPipelineModal from './RunPipelineModal';
import RunDetailModal, { type PipelineRunDetail } from './RunDetailModal';
import { StepTrack } from './StepTrack';

interface PipelineStats {
  readonly total_runs: number;
  readonly completed: number;
  readonly failed: number;
  readonly running: number;
  readonly last_success: string | null;
  readonly last_failure: string | null;
}

interface PipelineRunsListResponse {
  readonly items: ReadonlyArray<PipelineRunDetail>;
  readonly total: number;
  readonly page: number;
  readonly page_size: number;
  readonly total_pages: number;
}

interface PipelineRunsClientProps {
  readonly pipelineStats: PipelineStats;
  readonly latestRun: PipelineRunDetail | null;
  readonly pipelineRuns: PipelineRunsListResponse | null;
  readonly commands: readonly PipelineCommand[] | null;
  readonly statusFilter: string;
  readonly currentPage: number;
}

const AUTO_REFRESH_MS = 15_000;

const statusOptions = [
  { label: 'All', value: '' },
  { label: 'Running', value: 'running' },
  { label: 'Completed', value: 'completed' },
  { label: 'Failed', value: 'failed' },
];

function describeCommand(command: PipelineCommand): string {
  const parts = [command.step ? `Only ${stepLabel(command.step)}` : 'Full run'];
  if (command.dry_run) parts.push('dry run');
  if (command.process_all) parts.push('clean up every job');
  if (command.test_mode) parts.push('clean-up test mode');
  if (command.limit) parts.push(`limit ${command.limit.toLocaleString('en-US')}`);
  return parts.join(', ');
}

function runsPageUrl(page: number, status: string): string {
  const params = new URLSearchParams();
  if (status) params.set('status', status);
  if (page > 1) params.set('page', String(page));
  const query = params.toString();
  return query ? `/admin/pipeline?${query}` : '/admin/pipeline';
}

export default function PipelineRunsClient({
  pipelineStats,
  latestRun,
  pipelineRuns,
  commands,
  statusFilter,
  currentPage,
}: PipelineRunsClientProps) {
  const router = useRouter();
  const message = useAdminMessage();
  const [runModalOpen, setRunModalOpen] = useState(false);
  const [selectedRun, setSelectedRun] = useState<PipelineRunDetail | null>(null);

  const activeCommands =
    commands?.filter((command) => command.status === 'pending' || command.status === 'running')
      .length ?? 0;
  const isActive = latestRun?.status === 'running' || activeCommands > 0;

  // Keep the page live while something is running or waiting in the queue.
  useEffect(() => {
    if (!isActive) return;
    const timer = window.setInterval(() => router.refresh(), AUTO_REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [isActive, router]);

  const handleQueued = () => {
    setRunModalOpen(false);
    message.success('Run queued');
    router.refresh();
  };

  const commandColumns: AdminColumn<PipelineCommand>[] = [
    {
      title: 'Queued',
      dataIndex: 'created_at',
      key: 'created_at',
      width: 190,
      priority: 'secondary',
      render: (value: string) => <AdminTime value={value} />,
    },
    {
      title: 'Status',
      dataIndex: 'status',
      key: 'status',
      width: 110,
      priority: 'secondary',
      render: (status: string) => <AdminTag color={getStatusColor(status)}>{status}</AdminTag>,
    },
    {
      title: 'What',
      key: 'what',
      priority: 'primary',
      render: (_: unknown, command: PipelineCommand) => describeCommand(command),
    },
    {
      title: 'Requested by',
      dataIndex: 'requested_by_email',
      key: 'requested_by_email',
      ellipsis: true,
      priority: 'detail',
      render: (value: string | null | undefined) => value || '—',
    },
    {
      title: 'Result',
      key: 'result',
      ellipsis: true,
      priority: 'detail',
      render: (_: unknown, command: PipelineCommand) => {
        if (command.error_message) {
          return <span className="text-danger-text">{command.error_message}</span>;
        }
        if (command.status === 'running' && command.started_at) {
          return (
            <>
              Started <AdminTime value={command.started_at} mode="relative" />
            </>
          );
        }
        if (command.completed_at) {
          return (
            <>
              Finished <AdminTime value={command.completed_at} mode="relative" />
            </>
          );
        }
        return '—';
      },
    },
  ];

  const runColumns: AdminColumn<PipelineRunDetail>[] = [
    {
      title: 'Started',
      dataIndex: 'started_at',
      key: 'started_at',
      width: 200,
      priority: 'primary',
      render: (value: string) => <AdminTime value={value} />,
    },
    {
      title: 'Status',
      dataIndex: 'status',
      key: 'status',
      width: 110,
      priority: 'secondary',
      render: (status: string) => <AdminTag color={getStatusColor(status)}>{status}</AdminTag>,
    },
    {
      title: 'Duration',
      key: 'duration',
      width: 100,
      priority: 'secondary',
      render: (_: unknown, run: PipelineRunDetail) => (
        <span className="tabular-nums">
          {run.completed_at ? formatDuration(run.started_at, run.completed_at) : 'In progress'}
        </span>
      ),
    },
    {
      title: 'Last step',
      dataIndex: 'step_completed',
      key: 'step_completed',
      width: 150,
      priority: 'detail',
      render: (step: string | null) => stepLabel(step),
    },
    {
      title: 'Error',
      dataIndex: 'error_message',
      key: 'error_message',
      ellipsis: true,
      priority: 'detail',
      render: (_: string | null, run: PipelineRunDetail) =>
        run.error_message ? (
          <span className="text-danger-text">
            {run.error_step ? `${stepLabel(run.error_step)}: ` : ''}
            {run.error_message}
          </span>
        ) : (
          '—'
        ),
    },
  ];

  return (
    <div className="space-y-6">
      <PageHeader
        title="Pipeline"
        description="Fetches jobs from the boards, then cleans, classifies and embeds them."
        actions={
          <>
            <Button variant="secondary" size="sm" onClick={() => router.refresh()}>
              <RefreshCw className="h-4 w-4" />
              Refresh
            </Button>
            <Button variant="primary" size="sm" onClick={() => setRunModalOpen(true)}>
              <Play className="h-4 w-4" />
              Run pipeline
            </Button>
          </>
        }
      />

      {isActive && (
        <p role="status" className="text-foreground-muted text-sm">
          A run is in progress or queued. This page refreshes every {AUTO_REFRESH_MS / 1000}{' '}
          seconds.
        </p>
      )}

      <AdminCard
        title="Latest run"
        extra={
          latestRun && (
            <Button variant="outline" size="sm" onClick={() => setSelectedRun(latestRun)}>
              View details
            </Button>
          )
        }
      >
        {latestRun ? (
          <div className="space-y-5">
            <StepTrack run={latestRun} />
            <dl className="grid grid-cols-2 gap-4 text-sm sm:grid-cols-4">
              <div>
                <dt className="text-foreground-muted text-xs">Status</dt>
                <dd className="mt-0.5">
                  <AdminTag color={getStatusColor(latestRun.status)}>{latestRun.status}</AdminTag>
                </dd>
              </div>
              <div>
                <dt className="text-foreground-muted text-xs">Started</dt>
                <dd className="text-foreground mt-0.5">
                  <AdminTime value={latestRun.started_at} />
                </dd>
              </div>
              <div>
                <dt className="text-foreground-muted text-xs">Duration</dt>
                <dd className="text-foreground mt-0.5 tabular-nums">
                  {latestRun.completed_at
                    ? formatDuration(latestRun.started_at, latestRun.completed_at)
                    : 'In progress'}
                </dd>
              </div>
              <div>
                <dt className="text-foreground-muted text-xs">History</dt>
                <dd className="text-foreground mt-0.5">
                  {pipelineStats.completed.toLocaleString('en-US')} completed,{' '}
                  {pipelineStats.failed.toLocaleString('en-US')} failed
                </dd>
              </div>
            </dl>
            {latestRun.status === 'failed' && latestRun.error_message && (
              <div className="border-danger/40 bg-danger/5 rounded-lg border p-3 text-sm">
                <span className="text-danger-text font-semibold">
                  Failed{latestRun.error_step ? ` in ${stepLabel(latestRun.error_step)}` : ''}:
                </span>{' '}
                <span className="text-foreground">{latestRun.error_message}</span>
              </div>
            )}
            <p className="text-foreground-muted text-sm">
              Last success <AdminTime value={pipelineStats.last_success} mode="relative" />. Last
              failure <AdminTime value={pipelineStats.last_failure} mode="relative" />.
            </p>
          </div>
        ) : (
          <div className="py-6 text-center">
            <p className="text-foreground-secondary text-sm">No pipeline runs recorded yet.</p>
            <Button className="mt-3" size="sm" onClick={() => setRunModalOpen(true)}>
              <Play className="h-4 w-4" />
              Queue the first run
            </Button>
          </div>
        )}
      </AdminCard>

      <AdminCard title="Run queue" description="Runs requested from this panel, newest first" flush>
        {commands ? (
          <AdminTable
            dataSource={commands}
            columns={commandColumns}
            rowKey="id"
            size="small"
            bordered={false}
            emptyText="Nothing has been queued from the panel yet."
          />
        ) : (
          <p role="alert" className="text-danger-text px-5 py-4 text-sm">
            The run queue could not be loaded.
          </p>
        )}
      </AdminCard>

      <AdminCard
        title="Run history"
        description="Select a run to see what it did"
        flush
        extra={
          <nav aria-label="Filter runs by status" className="flex flex-wrap gap-1">
            {statusOptions.map((option) => (
              <Link
                key={option.value}
                href={runsPageUrl(1, option.value)}
                aria-current={statusFilter === option.value ? 'page' : undefined}
                className={`rounded-md px-3 py-1 text-sm ${
                  statusFilter === option.value
                    ? 'bg-accent text-on-accent'
                    : 'text-foreground-secondary hover:bg-surface-subtle'
                }`}
              >
                {option.label}
              </Link>
            ))}
          </nav>
        }
      >
        {pipelineRuns ? (
          <AdminTable
            dataSource={pipelineRuns.items}
            columns={runColumns}
            rowKey="id"
            size="small"
            bordered={false}
            onRow={(run) => ({
              onClick: () => setSelectedRun(run),
              className: 'cursor-pointer',
            })}
            pagination={{
              current: currentPage,
              pageSize: 20,
              total: pipelineRuns.total,
              buildPageUrl: (page) => runsPageUrl(page, statusFilter),
            }}
            emptyText="No runs match this filter."
          />
        ) : (
          <p role="alert" className="text-danger-text px-5 py-4 text-sm">
            Run history could not be loaded.
          </p>
        )}
      </AdminCard>

      <RunPipelineModal
        isOpen={runModalOpen}
        onClose={() => setRunModalOpen(false)}
        onQueued={handleQueued}
      />
      <RunDetailModal run={selectedRun} onClose={() => setSelectedRun(null)} />
    </div>
  );
}
