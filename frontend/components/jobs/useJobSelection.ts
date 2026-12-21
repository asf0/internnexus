'use client';

import { useMemo, useCallback } from 'react';
import { useSearchParams } from 'next/navigation';
import { generateJobSlug, findJobBySlug } from '@/lib/utils';
import type { JobSummary } from '@/lib/types/job';

/**
 * Opens or closes the detail panel as a history entry. The panel is rendered
 * from the jobs already on the page, so this must not be a router navigation,
 * which would render the whole home page on the server again. Next syncs
 * pushState with useSearchParams. That sync is a transition, so the live URL,
 * not the hook's value, is the one to build on.
 */
function pushSelected(slug: string | null) {
  const params = new URLSearchParams(window.location.search);
  // Already there: unlike router.push, pushState would add a duplicate entry.
  if (params.get('selected') === slug) return;
  if (slug) params.set('selected', slug);
  else params.delete('selected');
  const query = params.toString();
  window.history.pushState(null, '', query ? `?${query}` : window.location.pathname);
}

export function useJobSelection(jobs: JobSummary[]) {
  const searchParams = useSearchParams();

  const selectedSlug = searchParams.get('selected');

  const selectedJob = useMemo(() => {
    if (!selectedSlug) return null;
    return findJobBySlug(jobs, selectedSlug) || null;
  }, [selectedSlug, jobs]);

  const handleJobClick = useCallback((job: JobSummary) => {
    pushSelected(generateJobSlug(job.title, job.company, job.id));
  }, []);

  const handleClose = useCallback(() => pushSelected(null), []);

  const buildPageUrl = useCallback(
    (page: number) => {
      const params = new URLSearchParams(searchParams.toString());
      params.set('page', page.toString());
      params.delete('selected');
      return `/?${params.toString()}`;
    },
    [searchParams]
  );

  return {
    selectedSlug,
    selectedJob,
    handleJobClick,
    handleClose,
    buildPageUrl,
  };
}
