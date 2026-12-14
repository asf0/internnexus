export const BACKEND_URL = process.env.BACKEND_URL || 'http://localhost:8000';

/** Strip trailing slashes so path joins never produce `//`. */
export function normalizeBaseUrl(value: string): string {
  return value.trim().replace(/\/+$/, '');
}

const baseUrl = process.env.NEXT_PUBLIC_BASE_URL;
if (!baseUrl) {
  throw new Error('NEXT_PUBLIC_BASE_URL environment variable is required');
}
/**
 * Site origin with no trailing slash. Every absolute URL is built as
 * `${BASE_URL}/path`, so a configured `https://host/` would otherwise yield
 * `https://host//path`, which the server 308-redirects: canonicals and
 * sitemap entries would all point at redirects.
 */
export const BASE_URL = normalizeBaseUrl(baseUrl);

const parseBooleanFlag = (value: string | undefined, defaultValue: boolean): boolean => {
  if (value === undefined) return defaultValue;
  return value.toLowerCase() === 'true';
};

export const SHOW_JOB_COUNT = parseBooleanFlag(process.env.NEXT_PUBLIC_SHOW_JOB_COUNT, true);

export const ENABLE_CREDENTIAL_AUTH = parseBooleanFlag(
  process.env.NEXT_PUBLIC_ENABLE_CREDENTIAL_AUTH,
  true
);
