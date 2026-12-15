export function getStatusColor(status: string): string {
  switch (status) {
    case 'completed':
      return 'green';
    case 'running':
      return 'blue';
    case 'pending':
      return 'orange';
    case 'failed':
      return 'red';
    default:
      return 'default';
  }
}

/** Human labels for the job enums the backend stores (see pipeline/domain/schemas.py). */
const JOB_TYPE_LABELS: Record<string, string> = {
  internship: 'Internship',
  full_time: 'Full-time',
  part_time: 'Part-time',
};

const WORK_MODE_LABELS: Record<string, string> = {
  remote: 'Remote',
  hybrid: 'Hybrid',
  on_site: 'On-site',
};

const JOB_TYPE_COLORS: Record<string, string> = {
  internship: 'purple',
  full_time: 'green',
  part_time: 'blue',
};

const WORK_MODE_COLORS: Record<string, string> = {
  remote: 'green',
  hybrid: 'purple',
  on_site: 'blue',
};

export const JOB_TYPE_OPTIONS = Object.entries(JOB_TYPE_LABELS).map(([value, label]) => ({
  value,
  label,
}));

export const WORK_MODE_OPTIONS = Object.entries(WORK_MODE_LABELS).map(([value, label]) => ({
  value,
  label,
}));

const ACRONYMS: Record<string, string> = { mcp: 'MCP', api: 'API', url: 'URL', id: 'ID', ai: 'AI' };

/** Turns `snake_case` / `kebab-case` identifiers into "Sentence case" words. */
export function humanize(value: string): string {
  const words = value
    .replaceAll(/[_-]+/g, ' ')
    .trim()
    .split(' ')
    .map((word) => ACRONYMS[word.toLowerCase()] ?? word)
    .join(' ');
  return words.charAt(0).toUpperCase() + words.slice(1);
}

export function jobTypeLabel(value: string | null | undefined): string | null {
  if (!value) return null;
  return JOB_TYPE_LABELS[value] ?? humanize(value);
}

export function workModeLabel(value: string | null | undefined): string | null {
  if (!value) return null;
  return WORK_MODE_LABELS[value] ?? humanize(value);
}

export function jobTypeColor(value: string | null | undefined): string {
  return (value && JOB_TYPE_COLORS[value]) || 'default';
}

export function workModeColor(value: string | null | undefined): string {
  return (value && WORK_MODE_COLORS[value]) || 'default';
}

/**
 * One date-time format for the whole admin panel: the viewer's local time with
 * its zone name, so a timestamp is never ambiguous between UTC and local.
 */
export function formatAdminDateTime(
  value: string | null | undefined,
  fallback = '—',
  timeZone?: string
): string {
  if (!value) return fallback;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return fallback;
  // The year only when it is not the current one keeps table cells on one line.
  // Compare years in the zone being displayed, or New Year's Eve reads wrong.
  const yearIn = (d: Date) =>
    new Intl.DateTimeFormat('en-US', { year: 'numeric', timeZone }).format(d);
  const sameYear = yearIn(date) === yearIn(new Date());
  return date.toLocaleString('en-US', {
    year: sameYear ? undefined : 'numeric',
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
    timeZoneName: 'short',
    timeZone,
  });
}

export function formatAdminDate(value: string | null | undefined, fallback = '—'): string {
  if (!value) return fallback;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return fallback;
  return date.toLocaleDateString('en-US', { year: 'numeric', month: 'short', day: 'numeric' });
}

/** "just now", "5 min ago", "3 h ago", "2 days ago"; future times read "in …". */
export function formatRelativeTime(
  value: string | null | undefined,
  now: number = Date.now(),
  fallback = 'never'
): string {
  if (!value) return fallback;
  const then = new Date(value).getTime();
  if (Number.isNaN(then)) return fallback;
  const diffSeconds = Math.round((now - then) / 1000);
  const abs = Math.abs(diffSeconds);
  let text: string;
  if (abs < 45) return 'just now';
  if (abs < 3600) text = `${Math.round(abs / 60)} min`;
  else if (abs < 86_400) text = `${Math.round(abs / 3600)} h`;
  else {
    const days = Math.round(abs / 86_400);
    text = `${days} ${days === 1 ? 'day' : 'days'}`;
  }
  return diffSeconds >= 0 ? `${text} ago` : `in ${text}`;
}

/** Hours elapsed since an ISO timestamp, or null when it is missing or invalid. */
export function hoursSince(
  value: string | null | undefined,
  now: number = Date.now()
): number | null {
  if (!value) return null;
  const then = new Date(value).getTime();
  if (Number.isNaN(then)) return null;
  return (now - then) / 3_600_000;
}

/**
 * Percentage change from `previous` to `current`. Null when there is no
 * baseline (previous is 0), because "+∞%" tells an admin nothing.
 */
export function percentChange(current: number, previous: number): number | null {
  if (previous === 0) return null;
  return ((current - previous) / previous) * 100;
}

export function formatNumber(value: number): string {
  return value.toLocaleString('en-US');
}

export function formatDuration(startedAt: string, completedAt: string | null): string {
  const start = new Date(startedAt).getTime();
  const end = completedAt ? new Date(completedAt).getTime() : Date.now();
  if (Number.isNaN(start) || Number.isNaN(end) || end < start) return '—';
  const seconds = Math.round((end - start) / 1000);
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ${seconds % 60}s`;
  return `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
}

const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Job, user and audit target ids are UUIDs; anything else never reaches a backend path. */
export function isUuid(value: string): boolean {
  return UUID_PATTERN.test(value);
}
