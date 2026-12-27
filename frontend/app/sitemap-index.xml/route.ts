import { fetchSitemapJobIds } from '@/lib/api';
import { BASE_URL } from '@/lib/config';
import { sitemapUrls } from '@/lib/sitemap';

// Same short window as robots.txt, not the sitemaps' 24h: `docker build` has
// no backend, so this route is prerendered with the 0-jobs fallback and would
// otherwise advertise no job chunks for a day after every deploy. It is one
// count query, so revalidating every few minutes costs nothing.
export const revalidate = 300;

/**
 * Sitemap index for the sitemaps published by `app/sitemap.ts`.
 *
 * `generateSitemaps` serves them at `/sitemap/{id}.xml`, and `app/sitemap.xml`
 * is reserved by Next's metadata loader, so this index lives at
 * `/sitemap-index.xml`, is advertised from robots.txt, and is also exposed at
 * `/sitemap.xml` via a `beforeFiles` rewrite in `next.config.mjs`.
 *
 * Entries carry no `<lastmod>` (optional in the protocol): a regeneration
 * timestamp would claim every sitemap changed on every run, and a truthful
 * per-sitemap value would need an extra query per chunk.
 */
export async function GET(): Promise<Response> {
  // On failure fall back to 0 jobs, leaving the always-present hubs sitemap.
  // The next revalidation lists the rest once the backend is reachable.
  const total = await fetchSitemapJobIds({ limit: 0 })
    .then((r) => r.total)
    .catch(() => 0);

  const entries = sitemapUrls(total, BASE_URL)
    .map((loc) => `  <sitemap>\n    <loc>${loc}</loc>\n  </sitemap>`)
    .join('\n');

  const xml = `<?xml version="1.0" encoding="UTF-8"?>
<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
${entries}
</sitemapindex>
`;

  return new Response(xml, {
    headers: {
      'Content-Type': 'application/xml',
      'Cache-Control': 'public, max-age=0, must-revalidate',
    },
  });
}
