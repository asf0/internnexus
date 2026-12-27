/**
 * Shared sitemap chunking maths.
 *
 * Lives here rather than in `app/sitemap.ts` because Next's metadata route
 * loader rewrites that file's exports; importing helpers out of it from
 * `app/robots.ts` would depend on that transform's internals.
 */

import type { MetadataRoute } from 'next';
import { categorySlug, companySlug } from './hub-slugs';

/** The sitemap protocol caps a single file at 50,000 URLs. */
export const URLS_PER_SITEMAP = 50000;

/** Static pages plus hub pages; all of it goes in the `hubs` sitemap. */
export function buildStaticRoutes(
  baseUrl: string,
  hubs: { companies: string[]; categories: string[] } = { companies: [], categories: [] },
  now: Date = new Date()
): MetadataRoute.Sitemap {
  const routes: MetadataRoute.Sitemap = [
    {
      url: baseUrl,
      lastModified: now,
      changeFrequency: 'daily',
      priority: 1,
    },
    {
      url: `${baseUrl}/about`,
      lastModified: new Date('2026-07-03'),
      changeFrequency: 'monthly',
      priority: 0.4,
    },
    {
      url: `${baseUrl}/privacy`,
      lastModified: new Date('2026-07-03'),
      changeFrequency: 'monthly',
      priority: 0.3,
    },
    {
      url: `${baseUrl}/terms`,
      lastModified: new Date('2026-07-03'),
      changeFrequency: 'monthly',
      priority: 0.3,
    },
    {
      url: `${baseUrl}/companies`,
      lastModified: now,
      changeFrequency: 'daily',
      priority: 0.7,
    },
    {
      url: `${baseUrl}/categories`,
      lastModified: now,
      changeFrequency: 'daily',
      priority: 0.7,
    },
  ];

  for (const company of hubs.companies) {
    routes.push({
      url: `${baseUrl}/companies/${companySlug(company)}`,
      changeFrequency: 'daily',
      priority: 0.6,
    });
  }
  for (const category of hubs.categories) {
    routes.push({
      url: `${baseUrl}/categories/${categorySlug(category)}`,
      changeFrequency: 'daily',
      priority: 0.6,
    });
  }
  return routes;
}

/** Id of the sitemap holding the static pages and every hub page. */
export const HUBS_SITEMAP_ID = 'hubs';

/**
 * Number of job sitemaps needed for `total` jobs. Zero jobs means zero job
 * sitemaps: the hubs sitemap always exists, so the set is never empty.
 */
export function jobChunkCount(total: number): number {
  if (!Number.isFinite(total) || total <= 0) return 0;
  return Math.ceil(total / URLS_PER_SITEMAP);
}

/**
 * Every sitemap id, in order: `hubs`, then `0..n-1` for job chunks.
 *
 * The single source of truth. `generateSitemaps`, the sitemap index and
 * robots.txt all derive from this, so they cannot advertise different sets.
 * Job chunks are independent of the hubs sitemap: chunk k is always jobs
 * [k * 50,000, (k + 1) * 50,000).
 */
export function sitemapIds(total: number): string[] {
  return [HUBS_SITEMAP_ID, ...Array.from({ length: jobChunkCount(total) }, (_, k) => String(k))];
}

/** Public URL of every sitemap, for the index and robots.txt. */
export function sitemapUrls(total: number, baseUrl: string): string[] {
  return sitemapIds(total).map((id) => `${baseUrl}/sitemap/${id}.xml`);
}

/**
 * What one sitemap id contains: the hubs sitemap, or a job slice. Null for an
 * id that `sitemapIds` could never produce.
 */
export function resolveSitemapId(
  id: string
): { kind: 'hubs' } | { kind: 'jobs'; offset: number; limit: number } | null {
  if (id === HUBS_SITEMAP_ID) return { kind: 'hubs' };
  if (!/^(?:0|[1-9]\d*)$/.test(id)) return null;
  const chunk = Number(id);
  const offset = chunk * URLS_PER_SITEMAP;
  if (!Number.isSafeInteger(offset)) return null;
  return { kind: 'jobs', offset, limit: URLS_PER_SITEMAP };
}

/**
 * Keep the hubs sitemap within the protocol limit. Static pages come first in
 * `routes`, so truncation only ever drops the tail of the hub pages. Reaching
 * 50,000 distinct companies and categories is not expected; splitting the
 * hubs sitemap would be the next step if it happens.
 */
export function capSitemapEntries<T>(routes: T[]): T[] {
  return routes.length > URLS_PER_SITEMAP ? routes.slice(0, URLS_PER_SITEMAP) : routes;
}
