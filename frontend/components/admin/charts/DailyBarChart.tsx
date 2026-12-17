'use client';

import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';

export interface DailyPoint {
  readonly date: string;
  readonly value: number;
}

interface DailyBarChartProps {
  readonly data: readonly DailyPoint[];
  /** What one bar counts, e.g. "Clicks"; used by the tooltip and the data table. */
  readonly valueLabel: string;
  readonly height?: number;
  readonly onSelectDate?: (date: string) => void;
}

function parseDay(date: string): Date {
  // Daily series are UTC calendar days ("YYYY-MM-DD"); pin them to UTC so a
  // viewer west of Greenwich does not see every bar labelled a day early.
  return new Date(`${date.slice(0, 10)}T00:00:00Z`);
}

function shortDay(date: string): string {
  return parseDay(date).toLocaleDateString('en-US', {
    month: 'short',
    day: 'numeric',
    timeZone: 'UTC',
  });
}

function longDay(date: string): string {
  return parseDay(date).toLocaleDateString('en-US', {
    weekday: 'short',
    month: 'short',
    day: 'numeric',
    timeZone: 'UTC',
  });
}

interface TooltipContentProps {
  readonly active?: boolean;
  readonly payload?: ReadonlyArray<{ readonly payload: DailyPoint }>;
  readonly valueLabel: string;
}

function DailyTooltip({ active, payload, valueLabel }: TooltipContentProps) {
  if (!active || !payload?.length) return null;
  const point = payload[0].payload;
  return (
    <div className="border-border bg-surface-raised text-foreground rounded-lg border px-3 py-2 text-xs shadow-md">
      <div className="text-foreground-muted">{longDay(point.date)}</div>
      <div className="mt-0.5 font-semibold tabular-nums">
        {point.value.toLocaleString('en-US')} {valueLabel.toLowerCase()}
      </div>
    </div>
  );
}

/** One measure per chart: different magnitudes never share an axis. */
export function DailyBarChart({
  data,
  valueLabel,
  height = 140,
  onSelectDate,
}: DailyBarChartProps) {
  const total = data.reduce((sum, point) => sum + point.value, 0);

  return (
    <figure className="m-0">
      <div style={{ height }} aria-hidden="true">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart
            data={data as DailyPoint[]}
            margin={{ top: 4, right: 0, bottom: 0, left: 0 }}
            barCategoryGap={2}
            onClick={
              onSelectDate
                ? (state) => {
                    // A click off the bars has no active index; Number(null)
                    // would be 0 and open the first day.
                    const raw = state?.activeTooltipIndex;
                    if (raw === null || raw === undefined || raw === '') return;
                    const index = Number(raw);
                    const point = Number.isInteger(index) ? data[index] : undefined;
                    if (point) onSelectDate(point.date);
                  }
                : undefined
            }
          >
            <CartesianGrid vertical={false} stroke="var(--border)" strokeOpacity={0.6} />
            <XAxis
              dataKey="date"
              tickFormatter={shortDay}
              tickLine={false}
              axisLine={false}
              minTickGap={24}
              tick={{ fill: 'var(--foreground-muted)', fontSize: 11 }}
            />
            <YAxis
              allowDecimals={false}
              tickLine={false}
              axisLine={false}
              width={36}
              tick={{ fill: 'var(--foreground-muted)', fontSize: 11 }}
            />
            <Tooltip
              cursor={{ fill: 'var(--surface-subtle)' }}
              content={<DailyTooltip valueLabel={valueLabel} />}
              isAnimationActive={false}
            />
            <Bar
              dataKey="value"
              fill="var(--accent)"
              radius={[3, 3, 0, 0]}
              isAnimationActive={false}
              className={onSelectDate ? 'cursor-pointer' : undefined}
            />
          </BarChart>
        </ResponsiveContainer>
      </div>
      {/* sr-only goes on a wrapper: a table ignores its 1px size and clipping,
          which leaves the caption visible under the chart. */}
      <div className="sr-only">
        <table>
          <caption>
            {valueLabel} per day, {total.toLocaleString('en-US')} in total
          </caption>
          <thead>
            <tr>
              <th scope="col">Date</th>
              <th scope="col">{valueLabel}</th>
            </tr>
          </thead>
          <tbody>
            {data.map((point) => (
              <tr key={point.date}>
                <td>{longDay(point.date)}</td>
                <td>{point.value}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </figure>
  );
}
