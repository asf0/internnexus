import { fetchJobCategories, fetchJobs } from '@/app/actions/admin';
import { getBackendToken } from '@/lib/auth.server';
import { normalizeSearchParams, parsePageParam, type SearchParamValue } from '@/lib/search-params';
import JobsClient, { type JobsFilters } from './JobsClient';

const PAGE_SIZE = 20;
const SORT_KEYS = new Set(['posted_at', 'title', 'company', 'click_count']);

export default async function AdminJobsPage({
  searchParams,
}: {
  readonly searchParams: Promise<Record<string, SearchParamValue>>;
}) {
  const tokenResult = await getBackendToken();
  if (!tokenResult.ok) {
    return (
      <div className="border-border text-foreground-secondary rounded border p-4 text-sm">
        Admin token unavailable. Please sign in again.
      </div>
    );
  }

  const params = normalizeSearchParams(await searchParams);
  const isActive =
    params.is_active === 'true' || params.is_active === 'false' ? params.is_active : 'all';
  const filters: JobsFilters = {
    page: parsePageParam(params.page),
    search: params.search ?? '',
    company: params.company ?? '',
    category: params.category ?? '',
    isActive,
    jobType: params.job_type ?? '',
    workMode: params.work_mode ?? '',
    sortBy: params.sort_by && SORT_KEYS.has(params.sort_by) ? params.sort_by : 'posted_at',
    sortOrder: params.sort_order === 'asc' ? 'asc' : 'desc',
  };

  const [jobs, categories] = await Promise.all([
    fetchJobs({
      page: filters.page,
      pageSize: PAGE_SIZE,
      search: filters.search,
      company: filters.company,
      category: filters.category,
      isActive: isActive === 'all' ? undefined : isActive === 'true',
      jobType: filters.jobType || undefined,
      workMode: filters.workMode || undefined,
      sortBy: filters.sortBy,
      sortOrder: filters.sortOrder,
    }),
    fetchJobCategories(),
  ]);

  return (
    <JobsClient
      jobs={jobs}
      categories={categories.data ?? []}
      filters={filters}
      pageSize={PAGE_SIZE}
    />
  );
}
