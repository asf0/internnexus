import type { Metadata } from 'next';
import { fetchCompanies } from '@/lib/api';
import { hubMetadata } from '@/lib/seo';
import { pageOpenGraphImage } from '@/lib/og-image';
import { buildCompanyHubSection } from '@/lib/hub-content';
import { HubPageView, resolveHubPage } from '@/components/hubs/HubPageView';
import { categorySlug, companySlug } from '@/lib/hub-slugs';

interface CompanyHubPageProps {
  params: Promise<{ slug: string }>;
  searchParams: Promise<{ page?: string }>;
}

async function resolveCompanyHub({ params, searchParams }: CompanyHubPageProps) {
  const { slug } = await params;
  return resolveHubPage({
    facet: 'company',
    slug,
    rawPage: (await searchParams).page,
    fetchNames: fetchCompanies,
    buildHubPath: (company) => `/companies/${companySlug(company)}`,
  });
}

export async function generateMetadata(props: CompanyHubPageProps): Promise<Metadata> {
  const { value: company, hubPath, page } = await resolveCompanyHub(props);

  return hubMetadata(
    hubPath,
    page,
    `${company} internships & entry-level jobs`,
    `Current internships and entry-level openings at ${company}, aggregated from its official careers site.`,
    pageOpenGraphImage({ title: company, subtitle: 'Internships & entry-level jobs' })
  );
}

export default async function CompanyHubPage(props: CompanyHubPageProps) {
  const { value: company, hubPath, page, data: hub } = await resolveCompanyHub(props);
  const section = buildCompanyHubSection(company, {
    total: hub.list.total,
    sample: hub.sample,
    locations: hub.locations,
  });

  return (
    <HubPageView
      heading={company}
      hubPath={hubPath}
      indexName="Companies"
      indexPath="/companies"
      page={page}
      hub={hub}
      section={section}
      showCompanyInJobRow={false}
      relatedHeading="Roles by category"
      relatedHref={(value) => `/categories/${categorySlug(value)}`}
    />
  );
}
