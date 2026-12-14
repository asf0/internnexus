import Link from 'next/link';
import { AlertTriangle, CheckCircle2, XCircle } from 'lucide-react';
import type { HealthLevel, HealthReading } from '@/lib/admin-health';

const LEVEL_STYLES: Record<
  HealthLevel,
  {
    readonly icon: typeof CheckCircle2;
    readonly text: string;
    readonly bar: string;
    readonly label: string;
  }
> = {
  ok: { icon: CheckCircle2, text: 'text-success', bar: 'bg-success', label: 'OK' },
  warn: { icon: AlertTriangle, text: 'text-warning', bar: 'bg-warning', label: 'Needs attention' },
  bad: { icon: XCircle, text: 'text-danger', bar: 'bg-danger', label: 'Problem' },
};

/**
 * The dashboard's one loud element: each reading is an instrument with a
 * coloured top rule, an icon and a word, so its state never rests on colour alone.
 */
export function HealthStrip({ readings }: { readonly readings: readonly HealthReading[] }) {
  const problems = readings.filter((reading) => reading.level !== 'ok').length;
  return (
    <section aria-labelledby="health-heading">
      <div className="mb-3 flex items-baseline justify-between gap-3">
        <h2 id="health-heading" className="text-foreground text-base font-semibold">
          System health
        </h2>
        <p className="text-foreground-muted text-sm">
          {problems === 0
            ? 'Everything looks normal'
            : `${problems} ${problems === 1 ? 'item needs' : 'items need'} attention`}
        </p>
      </div>
      {/* gap-px over a border-coloured ground draws hairline dividers at every column count. */}
      <ul className="border-border bg-border grid grid-cols-1 gap-px overflow-hidden rounded-lg border sm:grid-cols-2 lg:grid-cols-5">
        {readings.map((reading) => {
          const style = LEVEL_STYLES[reading.level];
          const Icon = style.icon;
          return (
            <li
              key={reading.key}
              className="bg-surface relative sm:last:odd:col-span-2 lg:last:odd:col-span-1"
            >
              <span className={`absolute inset-x-0 top-0 h-0.5 ${style.bar}`} aria-hidden />
              <Link
                href={reading.href}
                className="hover:bg-surface-subtle focus-visible:ring-focus-ring block h-full px-4 pt-4 pb-3.5 focus-visible:ring-2 focus-visible:outline-none focus-visible:ring-inset"
              >
                <div className="text-foreground-muted flex items-center justify-between gap-2 text-sm">
                  <span>{reading.title}</span>
                  <Icon className={`h-4 w-4 shrink-0 ${style.text}`} aria-hidden />
                  <span className="sr-only">{style.label}</span>
                </div>
                <div className="text-foreground mt-1.5 text-lg leading-snug font-semibold">
                  {reading.value}
                </div>
                <div className="text-foreground-muted mt-0.5 text-xs">{reading.detail}</div>
              </Link>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
