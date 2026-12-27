export function getMatchColor(percentage: number): string {
  if (percentage >= 80) return 'bg-green-100 text-green-800 dark:bg-green-900 dark:text-green-300';
  if (percentage >= 60) return 'bg-blue-100 text-blue-800 dark:bg-blue-900 dark:text-blue-300';
  if (percentage >= 40) return 'bg-amber-100 text-amber-900 dark:bg-amber-950 dark:text-amber-200';
  return 'bg-gray-100 text-gray-800 dark:bg-gray-700 dark:text-gray-300';
}

/**
 * Formats a category slug into a readable label.
 * e.g., "software_engineering" → "Software Engineering"
 */
export function formatCategoryLabel(category: string | null | undefined): string {
  if (!category) return '';
  return category
    .split('_')
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(' ');
}

export function parseApiError(error: unknown, fallback = 'An error occurred'): string {
  if (!error || typeof error !== 'object') {
    return fallback;
  }

  const detail = (error as { detail?: unknown }).detail;
  if (typeof detail === 'string') return detail || fallback;
  if (Array.isArray(detail)) {
    const messages = detail
      .map((item) => {
        if (typeof item === 'string') return item.trim();
        if (item && typeof item === 'object' && 'msg' in item) {
          const msg = (item as { msg?: unknown }).msg;
          return typeof msg === 'string' ? msg.trim() : '';
        }
        return '';
      })
      .filter(Boolean);
    if (messages.length > 0) return messages.join('; ');
  }
  if (detail && typeof detail === 'object' && 'message' in detail) {
    const msg = (detail as { message?: unknown }).message;
    if (typeof msg === 'string' && msg) return msg;
  }

  const message = (error as { message?: unknown }).message;
  if (typeof message === 'string' && message) return message;

  return fallback;
}

export function generateJobSlug(title: string, company: string, id: string): string {
  const titleSlug = title
    .toLowerCase()
    .replaceAll(/[^a-z0-9\s-]/g, '')
    .replaceAll(/\s+/g, '-')
    .replaceAll(/-+/g, '-')
    .replaceAll(/(^-)|(-$)/g, '')
    .slice(0, 50);

  const companySlug = company
    .toLowerCase()
    .replaceAll(/[^a-z0-9\s-]/g, '')
    .replaceAll(/\s+/g, '-')
    .replaceAll(/-+/g, '-')
    .replaceAll(/(^-)|(-$)/g, '')
    .slice(0, 30);

  const idSuffix = id.slice(0, 8);

  return `${titleSlug}-at-${companySlug}-${idSuffix}`;
}

export function findJobBySlug<T extends { id: string; title: string; company: string }>(
  jobs: T[],
  slug: string
): T | undefined {
  const idSuffix = slug.slice(-8);
  return jobs.find((job) => job.id.startsWith(idSuffix));
}

/**
 * Backend answers that mean a job URL can never resolve: unknown (404),
 * deactivated (410) or malformed (422). Any other 4xx, notably a 429 rate
 * limit, says nothing about the job.
 */
export function isJobGoneStatus(status: number): boolean {
  return status === 404 || status === 410 || status === 422;
}

const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Job IDs are UUIDs; use before interpolating a client-supplied ID into a backend path. */
export function isUuid(value: unknown): value is string {
  return typeof value === 'string' && UUID_PATTERN.test(value);
}

const ISO_DATE_PATTERN = /^\d{4}-\d{2}-\d{2}$/;

/** A real calendar date as YYYY-MM-DD; use before putting a client-supplied date in a backend path. */
export function isIsoDate(value: unknown): value is string {
  if (typeof value !== 'string' || !ISO_DATE_PATTERN.test(value)) return false;
  const parsed = new Date(`${value}T00:00:00Z`);
  return !Number.isNaN(parsed.getTime()) && parsed.toISOString().startsWith(value);
}

export function toSafeHttpUrl(rawUrl: string | null | undefined): string | null {
  if (typeof rawUrl !== 'string') return null;

  const trimmed = rawUrl.trim();
  if (!trimmed) return null;

  try {
    const url = new URL(trimmed);
    if (url.protocol !== 'http:' && url.protocol !== 'https:') {
      return null;
    }
    if (url.username || url.password) {
      return null;
    }
    return url.toString();
  } catch {
    return null;
  }
}

export function isJobNew(postedAt: string | Date | null | undefined): boolean {
  if (!postedAt) return false;

  const date = postedAt instanceof Date ? postedAt : new Date(postedAt);
  if (Number.isNaN(date.getTime())) return false;

  const hoursAgo = (Date.now() - date.getTime()) / (1000 * 60 * 60);
  return hoursAgo >= 0 && hoursAgo <= 24;
}
