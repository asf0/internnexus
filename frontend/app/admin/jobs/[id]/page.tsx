import { fetchJob } from '@/app/actions/admin';
import { isUuid } from '@/lib/admin-utils';
import JobDetailClient from './JobDetailClient';

export default async function AdminJobDetailPage({
  params,
}: {
  readonly params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  // Only a UUID reaches the backend path; anything else is simply not found.
  const job = isUuid(id) ? await fetchJob(id) : null;
  const loadError = job && !job.data && job.status !== 404 ? job.error : undefined;
  return <JobDetailClient jobId={id} initialJob={job?.data ?? null} loadError={loadError} />;
}
