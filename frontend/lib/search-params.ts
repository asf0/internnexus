export type SearchParamValue = string | string[] | undefined;

/** Normalise a Next searchParams value (string | string[] | undefined) to its first string. */
export function firstParam(value: SearchParamValue): string | undefined {
  return Array.isArray(value) ? value[0] : value;
}

/** Normalise every entry of a searchParams object to a single string. */
export function normalizeSearchParams(
  params: Record<string, SearchParamValue>
): Record<string, string | undefined> {
  return Object.fromEntries(Object.entries(params).map(([k, v]) => [k, firstParam(v)]));
}

/** Backend rejects offsets over 100k rows (20 per page). */
export const MAX_LIST_PAGE = 5000;

export function parsePageParam(value: string | undefined): number {
  const parsed = Number.parseInt(value || '1', 10);
  if (!Number.isInteger(parsed) || parsed < 1) return 1;
  return Math.min(parsed, MAX_LIST_PAGE);
}

/**
 * The backend only gets a boolean flag it can parse; anything else is dropped.
 * `true` is normalised to `1`, the value the client-side list filters on.
 */
export function sanitizeSavedOnly(value: string | undefined): string | undefined {
  return value === '1' || value === 'true' ? '1' : undefined;
}
