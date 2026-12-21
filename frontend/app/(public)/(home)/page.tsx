import type { Metadata } from 'next';
import { Toolbar } from '@/components/toolbar';
import { JobList } from '@/components/jobs';
import { fetchJobs, fetchLocations, fetchCategories } from '@/lib/api';
import { BASE_URL, SHOW_JOB_COUNT } from '@/lib/config';
import { hasActiveHomeFilters, homeMetadata } from '@/lib/seo';
import { homeJsonLd } from '@/lib/home-jsonld';
import { auth } from '@/auth';
import { headers } from 'next/headers';
import { toSafeJsonLd } from '@/lib/security/jsonld';
import { loadHomeState } from '@/lib/home-state.server';
import { BackendError } from '@/lib/api.server';
import { getBackendToken } from '@/lib/auth.server';
import { sessionExpiredUrl } from '@/lib/session-expired';
import { redirect } from 'next/navigation';
import { normalizeSearchParams, parsePageParam, sanitizeSavedOnly } from '@/lib/search-params';

interface HomePageProps {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}

function toQueryString(params: Record<string, string | undefined>): string {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value) query.set(key, value);
  }
  return query.toString();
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

  // Saved jobs need an account. The sign-in URL carries no saved_only itself,
  // so neither redirect below can loop, whatever the backend answers.
  const signInUrl = `/?auth=required&callbackUrl=${encodeURIComponent(`/?${toQueryString(params)}`)}`;
  if (savedOnly && !session?.user) redirect(signInUrl);
  const expiredReturnTo = savedOnly ? signInUrl : '/';

  const tokenResult = session?.user ? await getBackendToken() : null;
  const backendToken = tokenResult?.ok ? tokenResult.token : undefined;
  const [homeState, data, locations, categories] = await Promise.all([
    session?.user ? loadHomeState(expiredReturnTo) : Promise.resolve(null),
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
        ).catch((error: unknown) => {
          // The backend revoked or no longer accepts this session.
          if (savedOnly && error instanceof BackendError && error.status === 401) {
            redirect(sessionExpiredUrl(expiredReturnTo));
          }
          throw error;
        }),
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

  const initialSavedJobIds = homeState?.saved_job_ids ?? [];
  const initialAppliedJobIds = homeState?.applied_job_ids ?? [];

  const totalPages = Math.max(1, Math.ceil(data.total / data.page_size));

  if (data.total > 0 && currentPage > totalPages) {
    redirect(`/?${toQueryString({ ...params, page: totalPages.toString() })}`);
  }

  // WebSite + Organization only on the clean homepage, never on filtered variants.
  const hasFilters = hasActiveHomeFilters(params);
  const jsonLd = hasFilters ? [] : homeJsonLd();
  // The headline total only on the unfiltered page, where it means "all open roles".
  const showTotal = SHOW_JOB_COUNT && !hasFilters && !isMatched && data.total > 0;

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
      <header className="max-w-3xl space-y-3 pt-2">
        <h1 className="text-foreground text-3xl font-bold tracking-tight text-balance sm:text-4xl">
          Internships &amp; entry-level jobs from company career sites
        </h1>
        <p className="text-foreground-secondary text-base text-pretty">
          {showTotal ? (
            <>
              Search{' '}
              <strong className="text-foreground font-semibold">
                {data.total.toLocaleString('en-US')} open roles
              </strong>{' '}
              pulled
            </>
          ) : (
            'Search open roles pulled'
          )}{' '}
          straight from company career sites and applicant tracking boards, all in one place. Narrow
          them down in a tap, or sign in to rank them against your resume.
        </p>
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
