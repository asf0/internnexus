import 'server-only';

import { cache } from 'react';
import { BACKEND_URL } from './config';
import { getClientForwardHeaders } from './client-forward-headers';
import { JobDetailSchema } from './schemas';
import { fetchRelatedJobs } from './api';
import { isJobGoneStatus, isUuid } from './utils';
import type { JobDetail } from './types/job';

const BACKEND_ERROR_RETRY_DELAY_MS = 250;

/**
 * Fetches the anonymous public representation of one job, once per request:
 * `generateMetadata` and the page share the call through `cache()`.
 *
 * Deliberately no-store. Next's fetch cache replaces a stored 200 only with
 * another 200, so once a job was deactivated (410) its page kept rendering the
 * old entry forever, and the on-disk cache has no size limit. The backend
 * already caches this response for five minutes.
 */
export const fetchPublicJobDetail = cache(async (jobId: string): Promise<JobDetail | null> => {
  // Malformed IDs can never exist; skip the backend.
  if (!isUuid(jobId)) return null;

  const load = (headers?: Record<string, string>): Promise<Response> =>
    fetch(`${BACKEND_URL}/jobs/${jobId}`, { cache: 'no-store', ...(headers && { headers }) });

  let response = await load().catch(() => null);

  if (response?.status === 429) {
    // Calls without a visitor address share one rate-limit bucket per job. When
    // a busy posting empties it, spend the visitor's own allowance instead.
    response = await load(await getClientForwardHeaders());
  } else if (!response || response.status >= 500) {
    // A 5xx or a refused connection is usually a transient deploy/restart, not
    // a content verdict. One quick retry keeps the render from surfacing an
    // error shell that crawlers record as a soft 404.
    await new Promise((resolve) => setTimeout(resolve, BACKEND_ERROR_RETRY_DELAY_MS));
    response = await load();
  }

  if (isJobGoneStatus(response.status)) return null;
  if (!response.ok) throw new Error(`Unable to load job details (${response.status})`);

  return JobDetailSchema.parse(await response.json());
});

export { fetchRelatedJobs };
