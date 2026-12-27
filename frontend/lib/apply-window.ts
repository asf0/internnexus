import { toSafeHttpUrl } from './utils';

/**
 * Opens a blank tab synchronously inside a user-activation handler so it is not
 * popup-blocked once we await tracking. Navigate it afterwards, and close it if
 * there is nothing to show. Returns null if the browser blocked it.
 */
export function openPlaceholderWindow(): Window | null {
  const placeholder = window.open('', '_blank');
  if (placeholder) {
    try {
      placeholder.opener = null;
    } catch {
      // Best effort; the apply target is an external site.
    }
  }
  return placeholder;
}

/**
 * Client-side twin of the backend's `add_utm_params` (backend/app/infra/url.py)
 * for applies that skip the tracking round trip: sets `utm_source=internnexus`
 * (overwriting an existing one), keeps other params and the fragment, and sorts
 * params by key. Returns the input unchanged if it is not a parseable URL.
 */
export function withUtmSource(url: string, source = 'internnexus'): string {
  try {
    const parsed = new URL(url);
    const entries = [...parsed.searchParams.entries()].filter(([key]) => key !== 'utm_source');
    entries.push(['utm_source', source]);
    entries.sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0));
    parsed.search = new URLSearchParams(entries).toString();
    return parsed.toString();
  } catch {
    return url;
  }
}

/**
 * Returns the URL with a `utm_source` param, or `null` when it is not a safe
 * http(s) URL (e.g. a stored `javascript:` URL), so callers never render it as
 * a link.
 */
export function toSafeUtmUrl(
  rawUrl: string | null | undefined,
  source = 'internnexus'
): string | null {
  const safeUrl = toSafeHttpUrl(rawUrl);
  return safeUrl ? withUtmSource(safeUrl, source) : null;
}
