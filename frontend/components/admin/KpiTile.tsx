import type { ReactNode } from 'react';
import { ArrowDownRight, ArrowUpRight, Minus } from 'lucide-react';
import { Sparkline } from '@/components/admin/charts/Sparkline';
import { percentChange } from '@/lib/admin-utils';

interface KpiTileProps {
  readonly title: string;
  readonly value: number | string;
  /** Previous-period value; renders a change badge against `value` when both are numbers. */
  readonly previous?: number;
  readonly comparisonLabel?: string;
  readonly trend?: readonly number[];
  readonly footer?: ReactNode;
}

function ChangeBadge({
  change,
  label,
}: {
  readonly change: number | null;
  readonly label: string;
}) {
  if (change === null) {
    return <span className="text-foreground-muted text-xs">No data for {label}</span>;
  }
  const rounded = Math.round(change);
  const Icon = rounded > 0 ? ArrowUpRight : rounded < 0 ? ArrowDownRight : Minus;
  const sign = rounded > 0 ? '+' : '';
  return (
    <span className="text-foreground-secondary inline-flex items-center gap-1 text-xs">
      <Icon className="h-3.5 w-3.5" aria-hidden />
      <span className="tabular-nums">
        {sign}
        {rounded}%
      </span>
      <span className="text-foreground-muted">vs {label}</span>
    </span>
  );
}

export function KpiTile({
  title,
  value,
  previous,
  comparisonLabel = 'previous 7 days',
  trend,
  footer,
}: KpiTileProps) {
  const change =
    typeof value === 'number' && previous !== undefined
      ? percentChange(value, previous)
      : undefined;
  return (
    <div className="border-border bg-surface flex flex-col rounded-lg border p-4">
      <div className="text-foreground-muted text-sm">{title}</div>
      <div className="text-foreground mt-1 text-3xl font-semibold tracking-tight tabular-nums">
        {typeof value === 'number' ? value.toLocaleString('en-US') : value}
      </div>
      <div className="mt-1 min-h-5">
        {change !== undefined && <ChangeBadge change={change} label={comparisonLabel} />}
        {footer}
      </div>
      {trend && trend.length > 1 && (
        <div className="mt-3">
          <Sparkline values={trend} label={`${title}: last ${trend.length} days`} />
        </div>
      )}
    </div>
  );
}
