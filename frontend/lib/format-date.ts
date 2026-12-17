const DATE_OPTIONS: Intl.DateTimeFormatOptions = {
  year: 'numeric',
  month: 'short',
  day: 'numeric',
  // Fixed zone: server (UTC) and browser must render the same text or React
  // reports a hydration mismatch.
  timeZone: 'UTC',
};

export function formatDisplayDate(value: string | number | Date): string {
  return new Date(value).toLocaleDateString('en-US', DATE_OPTIONS);
}

const HOUR_MS = 60 * 60 * 1000;
const DAY_MS = 24 * HOUR_MS;

/**
 * Short age for list views: "Just now", "5h ago", "3d ago", then the date
 * once it is a month old. Callers render it with suppressHydrationWarning: the
 * server and the browser can disagree at a unit boundary.
 */
export function formatRelativeDate(
  value: string | number | Date,
  now: number = Date.now()
): string {
  const time = new Date(value).getTime();
  if (Number.isNaN(time)) return '';
  const elapsed = now - time;
  if (elapsed < HOUR_MS) return 'Just now';
  if (elapsed < DAY_MS) return `${Math.floor(elapsed / HOUR_MS)}h ago`;
  if (elapsed < 30 * DAY_MS) return `${Math.floor(elapsed / DAY_MS)}d ago`;
  return formatDisplayDate(value);
}
