import Link from 'next/link';

export interface RankedBarItem {
  readonly key: string;
  readonly label: string;
  readonly value: number;
  readonly href?: string;
}

interface RankedBarsProps {
  readonly items: readonly RankedBarItem[];
  /** Rows shown before the rest fold into "Other". */
  readonly limit?: number;
  readonly emptyText?: string;
}

/**
 * Horizontal ranked bars as plain HTML: the label, the value and the bar are
 * one row, so the reading never depends on colour or hovering.
 */
export function RankedBars({
  items,
  limit = 10,
  emptyText = 'Nothing to show yet',
}: RankedBarsProps) {
  if (items.length === 0) {
    return <p className="text-foreground-muted py-6 text-center text-sm">{emptyText}</p>;
  }
  const sorted = [...items].sort((a, b) => b.value - a.value);
  const shown = sorted.slice(0, limit);
  const rest = sorted.slice(limit);
  const rows =
    rest.length > 0
      ? [
          ...shown,
          {
            key: '__other',
            label: `Other (${rest.length})`,
            value: rest.reduce((sum, item) => sum + item.value, 0),
          },
        ]
      : shown;
  const max = Math.max(...rows.map((row) => row.value), 1);

  return (
    <ul className="space-y-2.5">
      {rows.map((row) => {
        const label =
          'href' in row && row.href ? (
            <Link href={row.href} className="hover:text-accent-text truncate hover:underline">
              {row.label}
            </Link>
          ) : (
            <span className="truncate">{row.label}</span>
          );
        return (
          <li key={row.key} className="text-sm">
            <div className="text-foreground flex items-baseline justify-between gap-3">
              {label}
              <span className="text-foreground-secondary shrink-0 tabular-nums">
                {row.value.toLocaleString('en-US')}
              </span>
            </div>
            <div className="bg-surface-subtle mt-1 h-1.5 overflow-hidden rounded-full">
              <div
                className="bg-accent h-full rounded-full"
                style={{ width: `${Math.max((row.value / max) * 100, row.value > 0 ? 1 : 0)}%` }}
              />
            </div>
          </li>
        );
      })}
    </ul>
  );
}
