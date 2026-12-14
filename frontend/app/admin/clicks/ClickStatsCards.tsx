import { KpiTile } from '@/components/admin/KpiTile';
import type { ClickStats } from './types';

interface ClickStatsCardsProps {
  readonly clickStats: ClickStats;
}

export function ClickStatsCards({ clickStats }: ClickStatsCardsProps) {
  const trend = clickStats.daily_breakdown_14d.map((day) => day.clicks);
  const secondary = [
    { label: 'Last 24 hours', value: clickStats.clicks_last_24h.toLocaleString('en-US') },
    {
      label: 'Unique users, all time',
      value: clickStats.unique_users_total.toLocaleString('en-US'),
    },
    {
      label: 'Signed-out clicks',
      value: clickStats.anonymous_clicks_total.toLocaleString('en-US'),
    },
    {
      label: 'Daily average, 30 days',
      value: clickStats.avg_clicks_per_day_30d.toLocaleString('en-US', {
        maximumFractionDigits: 1,
      }),
    },
  ];

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <KpiTile title="Today" value={clickStats.clicks_today} />
        <KpiTile title="This week" value={clickStats.clicks_this_week} trend={trend} />
        <KpiTile title="This month" value={clickStats.clicks_this_month} />
        <KpiTile title="All time" value={clickStats.total_clicks} />
      </div>
      <dl className="border-border bg-surface grid grid-cols-2 gap-4 rounded-lg border px-5 py-4 lg:grid-cols-4">
        {secondary.map((item) => (
          <div key={item.label}>
            <dt className="text-foreground-muted text-xs">{item.label}</dt>
            <dd className="text-foreground mt-0.5 text-lg font-semibold tabular-nums">
              {item.value}
            </dd>
          </div>
        ))}
      </dl>
    </div>
  );
}
