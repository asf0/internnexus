import type { Metadata } from 'next';
import { fetchCategories } from '@/lib/api';
import { hubMetadata } from '@/lib/seo';
import { pageOpenGraphImage } from '@/lib/og-image';
import { buildCategoryHubSection } from '@/lib/hub-content';
import { HubPageView, resolveHubPage } from '@/components/hubs/HubPageView';
import { categorySlug, companySlug } from '@/lib/hub-slugs';
import { formatCategoryLabel } from '@/lib/utils';

interface CategoryHubPageProps {
  params: Promise<{ category: string }>;
  searchParams: Promise<{ page?: string }>;
}

async function resolveCategoryHub({ params, searchParams }: CategoryHubPageProps) {
  const { category: slug } = await params;
  const resolved = await resolveHubPage({
    facet: 'category',
    slug,
    rawPage: (await searchParams).page,
    fetchNames: fetchCategories,
    buildHubPath: (category) => `/categories/${categorySlug(category)}`,
  });
  return { ...resolved, label: formatCategoryLabel(resolved.value) };
}

export async function generateMetadata(props: CategoryHubPageProps): Promise<Metadata> {
  const { label, hubPath, page } = await resolveCategoryHub(props);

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
  const { value: category, label, hubPath, page, data: hub } = await resolveCategoryHub(props);
  const section = buildCategoryHubSection(category, {
    total: hub.list.total,
    sample: hub.sample,
    locations: hub.locations,
  });

  return (
    <HubPageView
      heading={`${label} jobs`}
      hubPath={hubPath}
      indexName="Categories"
      indexPath="/categories"
      page={page}
      hub={hub}
      section={section}
      showCompanyInJobRow
      relatedHeading="Top companies hiring"
      relatedHref={(value) => `/companies/${companySlug(value)}`}
    />
  );
}
