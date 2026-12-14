import type { Metadata } from 'next';
import Link from 'next/link';
import { headers } from 'next/headers';
import { notFound, permanentRedirect } from 'next/navigation';
import { fetchCompanies } from '@/lib/api';
import { BASE_URL } from '@/lib/config';
import { hubMetadata } from '@/lib/seo';
import { pageOpenGraphImage } from '@/lib/og-image';
import { loadHub } from '@/lib/hub-data';
import { buildCompanyHubSection, parseHubPage } from '@/lib/hub-content';
import { breadcrumbListJsonLd } from '@/lib/structured-data';
import { toSafeJsonLd } from '@/lib/security/jsonld';
import { HubSections } from '@/components/hubs/HubSections';
import { categorySlug, companySlug, fromHubSlug } from '@/lib/hub-slugs';

interface CompanyHubPageProps {
  params: Promise<{ slug: string }>;
  searchParams: Promise<{ page?: string }>;
}

// Resolve the request once for both generateMetadata and the page (loadHub is
// request-memoised). `?page=1` redirects to the clean URL; malformed or
// out-of-range pages 404 so every indexable URL is a real, unique page.
async function resolveHub({ params, searchParams }: CompanyHubPageProps) {
  const { slug } = await params;
  const parsed = parseHubPage((await searchParams).page);
  if (parsed.status === 'invalid') notFound();

  const company = fromHubSlug(slug, await fetchCompanies());
  if (!company) notFound();

  const hubPath = `/companies/${companySlug(company)}`;
  if (parsed.status === 'clean') permanentRedirect(hubPath);

  const page = parsed.page;
  const data = await loadHub('company', company, page);
  if (page > data.totalPages) notFound();
  return { company, hubPath, page, data };
}

export async function generateMetadata(props: CompanyHubPageProps): Promise<Metadata> {
  const { company, hubPath, page } = await resolveHub(props);

  return hubMetadata(
    hubPath,
    page,
    `${company} internships & entry-level jobs`,
    `Current internships and entry-level openings at ${company}, aggregated from its official careers site.`,
    pageOpenGraphImage({ title: company, subtitle: 'Internships & entry-level jobs' })
  );
}

export default async function CompanyHubPage(props: CompanyHubPageProps) {
  const { company, hubPath, page, data: hub } = await resolveHub(props);
  const nonce = (await headers()).get('x-nonce') ?? undefined;
  const data = hub.list;
  const totalPages = hub.totalPages;
  const section = buildCompanyHubSection(company, {
    total: data.total,
    sample: hub.sample,
    locations: hub.locations,
  });
  const breadcrumbs = breadcrumbListJsonLd([
    { name: 'Jobs', url: `${BASE_URL}/` },
    { name: 'Companies', url: `${BASE_URL}/companies` },
    { name: company, url: `${BASE_URL}${hubPath}` },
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
              href="/companies"
              className="text-foreground-secondary hover:text-foreground underline-offset-4 hover:underline"
            >
              Companies
            </Link>
          </li>
          <li aria-hidden="true" className="text-foreground-muted">
            /
          </li>
          <li aria-current="page" className="text-foreground-muted">
            {company}
          </li>
        </ol>
      </nav>

      <header className="space-y-2">
        <h1 className="text-foreground text-3xl font-semibold">{company}</h1>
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
              <p className="text-foreground-muted text-sm">{job.location}</p>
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
          relatedHeading="Roles by category"
          relatedHref={(value) => `/categories/${categorySlug(value)}`}
        />
      )}
    </div>
  );
}
