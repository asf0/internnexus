'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { RefreshCw } from 'lucide-react';
import { Button, PageHeader } from '@/components/ui';
import { HealthStrip } from '@/components/admin/HealthStrip';
import { KpiTile } from '@/components/admin/KpiTile';
import { DailyBarChart } from '@/components/admin/charts/DailyBarChart';
import { RankedBars } from '@/components/admin/charts/RankedBars';
import { AdminCard } from '@/components/admin/ui';
import { getHealthReadings } from '@/lib/admin-health';
import { formatCategoryLabel } from '@/lib/utils';
import type { AdminDailyActivity, AdminOverview } from '@/app/actions/admin';

interface TopJob {
  readonly job_id: string;
  readonly title: string;
  readonly company: string;
  readonly click_count: number;
}

interface AdminDashboardClientProps {
  readonly overview: AdminOverview;
  readonly daily: AdminDailyActivity | null;
  readonly jobsByCategory: Record<string, number> | null;
  readonly topJobs: readonly TopJob[] | null;
}

type DailyKey = 'clicks' | 'signups' | 'mcp_calls';

const ACTIVITY_CHARTS: ReadonlyArray<{ key: DailyKey; title: string; href: string }> = [
  { key: 'clicks', title: 'Apply clicks', href: '/admin/clicks' },
  { key: 'signups', title: 'New users', href: '/admin/users' },
  { key: 'mcp_calls', title: 'MCP calls', href: '/admin/agent-usage' },
];

function LoadError({ what }: { readonly what: string }) {
  return (
    <p role="alert" className="text-danger-text py-6 text-center text-sm">
      {what} could not be loaded. Reload the page to try again.
    </p>
  );
}

export default function AdminDashboardClient({
  overview,
  daily,
  jobsByCategory,
  topJobs,
}: AdminDashboardClientProps) {
  const router = useRouter();
  // Relative times are measured from when the server built the overview, so
  // server and client render the same text.
  const now = Date.parse(overview.generated_at);
  const readings = getHealthReadings(overview, now);
  const series = (key: DailyKey) => daily?.map((day) => day[key]) ?? [];
  const lastWeek = (key: DailyKey) => series(key).slice(-14);

  const categoryItems = Object.entries(jobsByCategory ?? {}).map(([category, count]) => ({
    key: category,
    label: formatCategoryLabel(category),
    value: count,
    href: `/admin/jobs?category=${encodeURIComponent(category)}`,
  }));

  return (
    <div className="space-y-8">
      <PageHeader
        title="Dashboard"
        description="What needs attention, and how the site is being used."
        actions={
          <Button variant="secondary" size="sm" onClick={() => router.refresh()}>
            <RefreshCw className="h-4 w-4" />
            Refresh
          </Button>
        }
      />

      <HealthStrip readings={readings} />

      <section aria-labelledby="kpi-heading">
        <h2 id="kpi-heading" className="text-foreground mb-3 text-base font-semibold">
          Last 7 days
        </h2>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
          <KpiTile
            title="Active jobs"
            value={overview.jobs.active}
            footer={
              <span className="text-foreground-muted text-xs">
                {overview.jobs.companies.toLocaleString('en-US')} companies ·{' '}
                {overview.jobs.total.toLocaleString('en-US')} jobs in total
              </span>
            }
          />
          <KpiTile
            title="Apply clicks"
            value={overview.clicks.last_7d}
            previous={overview.clicks.prev_7d}
            trend={lastWeek('clicks')}
          />
          <KpiTile
            title="New users"
            value={overview.users.new_7d}
            previous={overview.users.new_prev_7d}
            trend={lastWeek('signups')}
          />
          <KpiTile
            title="MCP calls"
            value={overview.mcp.calls_7d}
            previous={overview.mcp.calls_prev_7d}
            trend={lastWeek('mcp_calls')}
          />
        </div>
      </section>

      <AdminCard
        title="Activity"
        description="Last 30 days, by UTC day. Each chart has its own scale."
      >
        {daily ? (
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
            {ACTIVITY_CHARTS.map((chart) => {
              const total = series(chart.key).reduce((sum, value) => sum + value, 0);
              return (
                <div key={chart.key} className="min-w-0">
                  <div className="mb-2 flex items-baseline justify-between gap-2">
                    <Link
                      href={chart.href}
                      className="text-foreground hover:text-accent-text text-sm font-medium hover:underline"
                    >
                      {chart.title}
                    </Link>
                    <span className="text-foreground-muted text-sm tabular-nums">
                      {total.toLocaleString('en-US')} total
                    </span>
                  </div>
                  <DailyBarChart
                    data={daily.map((day) => ({ date: day.date, value: day[chart.key] }))}
                    valueLabel={chart.title}
                  />
                </div>
              );
            })}
          </div>
        ) : (
          <LoadError what="Daily activity" />
        )}
      </AdminCard>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <AdminCard
          title="Most clicked jobs"
          description="All time"
          extra={
            <Link href="/admin/clicks" className="text-accent-text text-sm hover:underline">
              Click analytics
            </Link>
          }
        >
          {topJobs === null ? (
            <LoadError what="Top jobs" />
          ) : topJobs.length === 0 ? (
            <p className="text-foreground-muted py-6 text-center text-sm">
              No apply clicks recorded yet.
            </p>
          ) : (
            <ol className="divide-border -my-2 divide-y">
              {topJobs.slice(0, 8).map((job) => (
                <li key={job.job_id} className="flex items-center justify-between gap-4 py-2.5">
                  <div className="min-w-0">
                    <Link
                      href={`/admin/jobs/${job.job_id}`}
                      className="text-foreground hover:text-accent-text block truncate text-sm font-medium hover:underline"
                    >
                      {job.title}
                    </Link>
                    <div className="text-foreground-muted truncate text-xs">{job.company}</div>
                  </div>
                  <span className="text-foreground-secondary shrink-0 text-sm tabular-nums">
                    {job.click_count.toLocaleString('en-US')}
                  </span>
                </li>
              ))}
            </ol>
          )}
        </AdminCard>

        <AdminCard
          title="Jobs by category"
          description="Active and inactive"
          extra={
            <Link href="/admin/jobs" className="text-accent-text text-sm hover:underline">
              All jobs
            </Link>
          }
        >
          {jobsByCategory === null ? (
            <LoadError what="Categories" />
          ) : (
            <RankedBars items={categoryItems} limit={10} emptyText="No categorised jobs yet." />
          )}
        </AdminCard>
      </div>
    </div>
  );
}
