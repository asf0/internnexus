import type { Metadata } from 'next';
import { UserMenu } from '@/components/common';
import { Toolbar } from '@/components/toolbar';
import { JobList } from '@/components/jobs';
import { fetchJobs, fetchLocations, fetchCategories } from '@/lib/api';
import { BASE_URL } from '@/lib/config';
import { hasActiveHomeFilters, homeMetadata } from '@/lib/seo';
import { homeJsonLd } from '@/lib/home-jsonld';
import Link from 'next/link';
import { auth } from '@/auth';
import { headers } from 'next/headers';
import { toSafeJsonLd } from '@/lib/security/jsonld';
import { fetchHomeState } from '@/app/actions/user';
import { getBackendToken } from '@/lib/auth.server';
import { redirect } from 'next/navigation';
import { normalizeSearchParams, parsePageParam, sanitizeSavedOnly } from '@/lib/search-params';

interface HomePageProps {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}

export async function generateMetadata({
  searchParams,
}: Readonly<HomePageProps>): Promise<Metadata> {
  return homeMetadata(normalizeSearchParams(await searchParams), BASE_URL);
}

export default async function HomePage({ searchParams }: Readonly<HomePageProps>) {
  const params = normalizeSearchParams(await searchParams);
  const nonce = (await headers()).get('x-nonce') ?? undefined;
  const currentPage = parsePageParam(params.page);
  const savedOnly = sanitizeSavedOnly(params.saved_only);
  const isMatched = params.matched === 'true';
  const session = await auth();
  const tokenResult = session?.user ? await getBackendToken() : null;
  const backendToken = tokenResult?.ok ? tokenResult.token : undefined;
  const [homeState, data, locations, categories] = await Promise.all([
    session?.user ? fetchHomeState() : Promise.resolve(null),
    isMatched
      ? Promise.resolve({ items: [], total: 0, page: 1, page_size: 20 })
      : fetchJobs(
          {
            page: currentPage,
            search: params.search,
            company: params.company,
            location: params.location,
            category: params.category,
            job_type: params.job_type,
            work_mode: params.work_mode,
            posted_within: params.posted_within,
            saved_only: savedOnly,
          },
          backendToken
        ),
    fetchLocations(
      {
        search: params.search,
        company: params.company,
        category: params.category,
        job_type: params.job_type,
        work_mode: params.work_mode,
        posted_within: params.posted_within,
        match_ids: undefined,
        saved_only: savedOnly,
      },
      backendToken
    ),
    fetchCategories(),
  ]);

  const unreadCount = homeState?.unread_count ?? 0;
  const initialSavedJobIds = homeState?.saved_job_ids ?? [];
  const initialAppliedJobIds = homeState?.applied_job_ids ?? [];

  const totalPages = Math.max(1, Math.ceil(data.total / data.page_size));

  if (data.total > 0 && currentPage > totalPages) {
    const normalizedParams = new URLSearchParams();
    for (const [key, value] of Object.entries(params)) {
      if (value) normalizedParams.set(key, value);
    }
    normalizedParams.set('page', totalPages.toString());
    redirect(`/?${normalizedParams.toString()}`);
  }

  // WebSite + Organization only on the clean homepage, never on filtered variants.
  const jsonLd = hasActiveHomeFilters(params) ? [] : homeJsonLd();

  return (
    <div className="space-y-6">
      {jsonLd.map((block) => (
        <script
          key={block['@type']}
          suppressHydrationWarning
          nonce={nonce}
          type="application/ld+json"
          dangerouslySetInnerHTML={{ __html: toSafeJsonLd(block) }}
        />
      ))}
      <header className="flex items-center justify-between gap-4">
        <div>
          <Link
            href="/"
            className="text-foreground text-2xl font-bold tracking-tight transition-opacity hover:opacity-80"
          >
            InternNexus
          </Link>
          <h1 className="text-foreground-secondary text-base font-semibold">
            Internships &amp; entry-level jobs from company career sites
          </h1>
          <p className="text-foreground-muted max-w-2xl text-sm">
            InternNexus aggregates current internships and entry-level roles straight from company
            career sites and applicant tracking boards, so you can search them in one place.
          </p>
        </div>
        <div className="flex items-center gap-4">
          <UserMenu
            user={session?.user}
            autoOpenAuthModal={params.auth === 'required'}
            postAuthRedirectPath={params.callbackUrl}
            unreadCount={unreadCount}
          />
        </div>
      </header>

      <Toolbar locations={locations} categories={categories} isAuthenticated={!!session?.user} />

      <JobList
        jobs={data.items}
        total={data.total}
        totalPages={totalPages}
        currentPage={currentPage}
        matched={isMatched}
        isAuthenticated={!!session?.user}
        initialSavedJobIds={initialSavedJobIds}
        initialAppliedJobIds={initialAppliedJobIds}
      />
    </div>
  );
}
