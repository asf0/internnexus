import { toSafeHttpUrl } from '@/lib/utils';

export function formatDateTime(dateString: string): string {
  return new Date(dateString).toLocaleString('en-US', {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    timeZone: 'UTC',
  });
}

export function formatDateShort(dateString: string): string {
  return new Date(dateString).toLocaleDateString('en-US', {
    month: 'short',
    day: 'numeric',
    timeZone: 'UTC',
  });
}

/**
 * Returns the URL with a utm_source param, or null when it is not a safe
 * http(s) URL (e.g. a stored `javascript:` URL), so callers never render it
 * as a link.
 */
export function addUtmParams(baseUrl: string, source = 'internnexus'): string | null {
  const safeUrl = toSafeHttpUrl(baseUrl);
  if (!safeUrl) return null;
  const url = new URL(safeUrl);
  url.searchParams.set('utm_source', source);
  return url.toString();
}
