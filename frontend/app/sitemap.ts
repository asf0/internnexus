import { MetadataRoute } from 'next';
import { PHASE_PRODUCTION_BUILD } from 'next/constants';
import { fetchCompanies, fetchCategories, fetchSitemapJobIds } from '../lib/api';
import { BASE_URL } from '../lib/config';
import { buildStaticRoutes, capSitemapEntries, resolveSitemapId, sitemapIds } from '../lib/sitemap';
import { categorySlug, companySlug } from '../lib/hub-slugs';

// Sitemaps are regenerated once a day rather than on every crawler hit. The
// route must stay statically cacheable for this to apply, so nothing it calls
// may use `cache: 'no-store'`.
export const revalidate = 86400;

// Chunks that generateSitemaps did not enumerate are still served, generated
// on first request and then cached like any other. This is what lets the
// image build without a backend; see the fallback in generateSitemaps.
export const dynamicParams = true;

// Layout: `hubs` holds the static pages and every company/category hub; job
// chunks `0..n-1` hold exactly 50,000 jobs each, independent of the hubs. The
// id list itself comes from sitemapIds, shared with the index and robots.txt.
export async function generateSitemaps(): Promise<{ id: string }[]> {
  try {
    // limit=0 asks the backend for the count alone, skipping the id query.
    const { total } = await fetchSitemapJobIds({ limit: 0 });
    return sitemapIds(total).map((id) => ({ id }));
  } catch (error) {
    // `next build` runs inside `docker build`, where the backend container is
    // not on the network. Prerendering nothing keeps the build green, and
    // every sitemap (hubs included) is generated on its first request via
    // dynamicParams. Prerendering the hubs sitemap here instead would bake a
    // hub-less copy into each image and serve it for a full revalidate window
    // after every deploy.
    if (process.env.NEXT_PHASE === PHASE_PRODUCTION_BUILD) return [];
    // At runtime Next calls this on every request and regeneration, and 404s
    // (then caches the 404 for the revalidate window) any id missing from the
    // list. Failing instead keeps the previous good copy during revalidation,
    // e.g. while the backend is down mid-migration under maintenance mode.
    throw error;
  }
}

export default async function sitemap(props: {
  id: Promise<string>;
}): Promise<MetadataRoute.Sitemap> {
  const target = resolveSitemapId(await props.id);
  if (!target) return [];

  if (target.kind === 'jobs') {
    const { items } = await fetchSitemapJobIds({ limit: target.limit, offset: target.offset });
    return items.map((job) => ({
      url: `${BASE_URL}/jobs/${job.id}`,
      // The job's own posting date, not `new Date()`. Stamping today onto every
      // entry claims the whole catalogue changed daily, which teaches crawlers
      // to ignore the field.
      lastModified: job.posted_at ? new Date(job.posted_at) : undefined,
      changeFrequency: 'weekly',
      priority: 0.8,
    }));
  }

  // The facet fetches resolve to [] on a backend error response, which is
  // indistinguishable from "no hubs". This sitemap is cached for a day, so a
  // hub-less copy rendered during a backend hiccup (or mid-migration while
  // maintenance mode is on, when crawlers can still reach sitemaps) would
  // stick. When jobs exist but either facet came back empty, fail instead: during
  // revalidation Next keeps serving the previous good copy.
  const [companies, categories, jobTotal] = await Promise.all([
    fetchCompanies(),
    fetchCategories(),
    fetchSitemapJobIds({ limit: 0 }).then((r) => r.total),
  ]);
  if (jobTotal > 0 && (companies.length === 0 || categories.length === 0)) {
    throw new Error('Hub sitemap: backend returned no companies or categories while jobs exist');
  }

  return capSitemapEntries(
    buildStaticRoutes(BASE_URL, {
      companies: companies.map(companySlug),
      categories: categories.map(categorySlug),
    })
  );
}
