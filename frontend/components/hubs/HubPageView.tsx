import Link from 'next/link';
import { headers } from 'next/headers';
import { notFound, permanentRedirect } from 'next/navigation';
import { BASE_URL } from '@/lib/config';
import { loadHub, type HubData } from '@/lib/hub-data';
import { parseHubPage, type HubSection } from '@/lib/hub-content';
import { fromHubSlug } from '@/lib/hub-slugs';
import { breadcrumbListJsonLd } from '@/lib/structured-data';
import { toSafeJsonLd } from '@/lib/security/jsonld';
import { HubSections } from './HubSections';

interface ResolveHubOptions {
  facet: 'company' | 'category';
  slug: string;
  rawPage: string | string[] | undefined;
  fetchNames: () => Promise<string[]>;
  buildHubPath: (value: string) => string;
}

export interface ResolvedHub {
  value: string;
  hubPath: string;
  page: number;
  data: HubData;
}

/**
 * Resolve a hub route once for both `generateMetadata` and the page (`loadHub`
 * is request-memoised). `?page=1` redirects to the clean URL; malformed or
 * out-of-range pages 404 so every indexable URL is a real, unique page.
 */
export async function resolveHubPage({
  facet,
  slug,
  rawPage,
  fetchNames,
  buildHubPath,
}: ResolveHubOptions): Promise<ResolvedHub> {
  const parsed = parseHubPage(rawPage);
  if (parsed.status === 'invalid') notFound();

  const value = fromHubSlug(slug, await fetchNames());
  if (!value) notFound();

  const hubPath = buildHubPath(value);
  if (parsed.status === 'clean') permanentRedirect(hubPath);

  const page = parsed.page;
  const data = await loadHub(facet, value, page);
  if (page > data.totalPages) notFound();
  return { value, hubPath, page, data };
}

interface HubPageViewProps {
  heading: string;
  hubPath: string;
  indexName: string;
  indexPath: string;
  page: number;
  hub: HubData;
  section: HubSection | null;
  showCompanyInJobRow: boolean;
  relatedHeading: string;
  relatedHref: (value: string) => string;
}

export async function HubPageView({
  heading,
  hubPath,
  indexName,
  indexPath,
  page,
  hub,
  section,
  showCompanyInJobRow,
  relatedHeading,
  relatedHref,
}: Readonly<HubPageViewProps>) {
  const nonce = (await headers()).get('x-nonce') ?? undefined;
  const data = hub.list;
  const totalPages = hub.totalPages;
  const breadcrumbs = breadcrumbListJsonLd([
    { name: 'Jobs', url: `${BASE_URL}/` },
    { name: indexName, url: `${BASE_URL}${indexPath}` },
    { name: heading, url: `${BASE_URL}${hubPath}` },
  ]);

  return (
    <div className="space-y-6">
      <script
        suppressHydrationWarning
        nonce={nonce}
        type="application/ld+json"
        dangerouslySetInnerHTML={{ __html: toSafeJsonLd(breadcrumbs) }}
      />
      <nav aria-label="Breadcrumb" className="text-sm">
        <ol className="flex flex-wrap items-center gap-1">
          <li>
            <Link
              href="/"
              className="text-foreground-secondary hover:text-foreground underline-offset-4 hover:underline"
            >
              Jobs
            </Link>
          </li>
          <li aria-hidden="true" className="text-foreground-muted">
            /
          </li>
          <li>
            <Link
              href={indexPath}
              className="text-foreground-secondary hover:text-foreground underline-offset-4 hover:underline"
            >
              {indexName}
            </Link>
          </li>
          <li aria-hidden="true" className="text-foreground-muted">
            /
          </li>
          <li aria-current="page" className="text-foreground-muted">
            {heading}
          </li>
        </ol>
      </nav>

      <header className="space-y-2">
        <h1 className="text-foreground text-3xl font-semibold">{heading}</h1>
        <p className="text-foreground-secondary text-sm">
          {data.total} current {data.total === 1 ? 'opening' : 'openings'}
        </p>
        {section && <p className="text-foreground-secondary max-w-3xl text-sm">{section.intro}</p>}
      </header>

      <ul className="space-y-3">
        {data.items.map((job) => (
          <li key={job.id}>
            <Link
              href={`/jobs/${job.id}`}
              className="border-border bg-surface hover:bg-surface-subtle block rounded-lg border px-4 py-3 transition-colors"
            >
              <p className="text-foreground font-medium">{job.title}</p>
              <p className="text-foreground-muted text-sm">
                {showCompanyInJobRow ? `${job.company} — ${job.location}` : job.location}
              </p>
            </Link>
          </li>
        ))}
      </ul>

      {totalPages > 1 && (
        <nav aria-label="Pagination" className="flex items-center gap-4">
          {page > 1 && (
            <Link
              href={page - 1 > 1 ? `${hubPath}?page=${page - 1}` : hubPath}
              className="text-foreground-secondary hover:text-foreground text-sm underline-offset-4 hover:underline"
            >
              ← Previous
            </Link>
          )}
          <span className="text-foreground-muted text-sm">
            Page {page} of {totalPages}
          </span>
          {page < totalPages && (
            <Link
              href={`${hubPath}?page=${page + 1}`}
              className="text-foreground-secondary hover:text-foreground text-sm underline-offset-4 hover:underline"
            >
              Next →
            </Link>
          )}
        </nav>
      )}

      {section && (
        <HubSections section={section} relatedHeading={relatedHeading} relatedHref={relatedHref} />
      )}
    </div>
  );
}
