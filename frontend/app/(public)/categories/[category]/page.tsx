import type { Metadata } from 'next';
import Link from 'next/link';
import { headers } from 'next/headers';
import { notFound, permanentRedirect } from 'next/navigation';
import { fetchCategories } from '@/lib/api';
import { BASE_URL } from '@/lib/config';
import { hubMetadata } from '@/lib/seo';
import { pageOpenGraphImage } from '@/lib/og-image';
import { loadHub } from '@/lib/hub-data';
import { buildCategoryHubSection, parseHubPage } from '@/lib/hub-content';
import { breadcrumbListJsonLd } from '@/lib/structured-data';
import { toSafeJsonLd } from '@/lib/security/jsonld';
import { HubSections } from '@/components/hubs/HubSections';
import { categorySlug, companySlug, fromHubSlug } from '@/lib/hub-slugs';
import { formatCategoryLabel } from '@/lib/utils';

interface CategoryHubPageProps {
  params: Promise<{ category: string }>;
  searchParams: Promise<{ page?: string }>;
}

// See the company hub: one shared, memoised resolution for metadata and page.
async function resolveHub({ params, searchParams }: CategoryHubPageProps) {
  const { category: slug } = await params;
  const parsed = parseHubPage((await searchParams).page);
  if (parsed.status === 'invalid') notFound();

  const category = fromHubSlug(slug, await fetchCategories());
  if (!category) notFound();

  const hubPath = `/categories/${categorySlug(category)}`;
  if (parsed.status === 'clean') permanentRedirect(hubPath);

  const page = parsed.page;
  const data = await loadHub('category', category, page);
  if (page > data.totalPages) notFound();
  return { category, label: formatCategoryLabel(category), hubPath, page, data };
}

export async function generateMetadata(props: CategoryHubPageProps): Promise<Metadata> {
  const { label, hubPath, page } = await resolveHub(props);

  return hubMetadata(
    hubPath,
    page,
    `${label} internships & entry-level jobs`,
    `Current ${label.toLowerCase()} internships and entry-level openings across all companies on InternNexus.`,
    pageOpenGraphImage({
      title: `${label} jobs`,
      subtitle: 'Internships & entry-level roles across companies',
    })
  );
}

export default async function CategoryHubPage(props: CategoryHubPageProps) {
  const { category, label, hubPath, page, data: hub } = await resolveHub(props);
  const nonce = (await headers()).get('x-nonce') ?? undefined;
  const data = hub.list;
  const totalPages = hub.totalPages;
  const section = buildCategoryHubSection(category, {
    total: data.total,
    sample: hub.sample,
    locations: hub.locations,
  });
  const breadcrumbs = breadcrumbListJsonLd([
    { name: 'Jobs', url: `${BASE_URL}/` },
    { name: 'Categories', url: `${BASE_URL}/categories` },
    { name: `${label} jobs`, url: `${BASE_URL}${hubPath}` },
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
              href="/categories"
              className="text-foreground-secondary hover:text-foreground underline-offset-4 hover:underline"
            >
              Categories
            </Link>
          </li>
          <li aria-hidden="true" className="text-foreground-muted">
            /
          </li>
          <li aria-current="page" className="text-foreground-muted">
            {label} jobs
          </li>
        </ol>
      </nav>

      <header className="space-y-2">
        <h1 className="text-foreground text-3xl font-semibold">{label} jobs</h1>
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
                {job.company} — {job.location}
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
        <HubSections
          section={section}
          relatedHeading="Top companies hiring"
          relatedHref={(value) => `/companies/${companySlug(value)}`}
        />
      )}
    </div>
  );
}
