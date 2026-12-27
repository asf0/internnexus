'use client';

import { useState, useEffect, useCallback, useRef } from 'react';
import { useSearchParams } from 'next/navigation';
import { fetchMatchPage } from '@/app/actions/match';
import { fetchJobPage } from '@/app/actions/jobs';
import { DEFAULT_PAGE_SIZE } from '@/lib/constants';
import type { JobSummary } from '@/lib/types/job';

interface UseJobListDataProps {
  readonly serverJobs: JobSummary[] | undefined;
  readonly serverTotal: number | undefined;
  readonly serverTotalPages: number | undefined;
  readonly currentPage: number;
  readonly matched: boolean;
  readonly savedJobIds: Set<string>;
  readonly sessionId: string | null;
  readonly isMatchStateLoading: boolean;
  readonly clearMatches: () => void;
}

export function useJobListData({
  serverJobs,
  serverTotal,
  serverTotalPages,
  currentPage,
  matched,
  savedJobIds,
  sessionId,
  isMatchStateLoading,
  clearMatches,
}: UseJobListDataProps) {
  const searchParams = useSearchParams();

  const [clientJobs, setClientJobs] = useState<JobSummary[]>([]);
  const [isLoading, setIsLoading] = useState(matched);
  const [settledQueryKey, setSettledQueryKey] = useState<string | null>(null);
  const [clientTotal, setClientTotal] = useState(0);
  const [pageScores, setPageScores] = useState<Map<string, number>>(new Map());
  // False when a saved-only match page came back holding jobs that are not
  // saved, i.e. a backend that ignores `saved_only`. Fixed at fetch time so a
  // later unsave (which keeps the card until the next fetch) cannot flip it.
  const [savedOnlyHonored, setSavedOnlyHonored] = useState(true);
  const [appendedJobs, setAppendedJobs] = useState<JobSummary[]>([]);
  const [isLoadingMore, setIsLoadingMore] = useState(false);
  const [lastLoadedPage, setLastLoadedPage] = useState(currentPage);
  const [listError, setListError] = useState<string | null>(null);

  // Bumped whenever the filters change so a late load-more response for the
  // previous filters cannot be appended to the new list.
  const loadMoreGeneration = useRef(0);

  // Read inside the matched fetch only to validate the response, never a
  // dependency: saving or unsaving a job must not refetch the matched page.
  const savedJobIdsRef = useRef(savedJobIds);
  savedJobIdsRef.current = savedJobIds;

  const searchQuery = searchParams.get('search') || '';
  const company = searchParams.get('company') || '';
  const location = searchParams.get('location') || '';
  const category = searchParams.get('category') || '';
  const jobType = searchParams.get('job_type') || '';
  const workMode = searchParams.get('work_mode') || '';
  const postedWithin = searchParams.get('posted_within') || '';
  const savedOnly = searchParams.get('saved_only') === '1';

  // Matched pages: the backend filters saved-only before paginating
  // (`saved_only` on GET /match/{session_id}) and returns the matching total, so
  // pagination covers every saved match. Only a backend that ignores the
  // parameter (savedOnlyHonored === false) falls back to the old page-local
  // filter and total.
  const matchedLegacyFilter = savedOnly && !savedOnlyHonored;
  const matchedJobs = matchedLegacyFilter
    ? clientJobs.filter((job) => savedJobIds.has(job.id))
    : clientJobs;
  const jobs = matched
    ? matchedJobs
    : [...(serverJobs || []), ...appendedJobs].filter(
        (job) => !savedOnly || savedJobIds.has(job.id)
      );
  const matchedTotal = matchedLegacyFilter ? matchedJobs.length : clientTotal;
  const total = matched ? matchedTotal : serverTotal || 0;
  const totalPagesComputed = matched
    ? Math.ceil(matchedTotal / DEFAULT_PAGE_SIZE)
    : serverTotalPages || 1;
  const hasMore = !matched && jobs.length > 0 && lastLoadedPage < totalPagesComputed;

  const matchedQueryKey = matched
    ? JSON.stringify([
        sessionId,
        currentPage,
        searchQuery,
        company,
        location,
        category,
        jobType,
        workMode,
        postedWithin,
        savedOnly,
      ])
    : null;

  useEffect(() => {
    if (!matched) {
      // A cancelled match request no longer clears the flag itself.
      setIsLoading(false);
      setSettledQueryKey(null);
      return;
    }
    if (isMatchStateLoading) return;

    let ignore = false;

    const loadMatchedJobs = async () => {
      setIsLoading(true);
      setListError(null);
      try {
        if (!sessionId) {
          if (ignore) return;
          setClientJobs([]);
          setClientTotal(0);
          return;
        }

        const data = await fetchMatchPage(sessionId, currentPage, DEFAULT_PAGE_SIZE, {
          search: searchQuery,
          company,
          location,
          category,
          job_type: jobType,
          work_mode: workMode,
          posted_within: postedWithin,
          saved_only: savedOnly ? 'true' : undefined,
        });

        if (ignore) return;

        if (data.error) {
          if (data.code === 'match_expired' || data.code === 'unauthorized') {
            clearMatches();
          }
          setClientJobs([]);
          setClientTotal(0);
          setListError(data.error);
        } else {
          const jobsFromMatches: JobSummary[] = data.matches.map((match) => ({
            id: match.job_id,
            source: '',
            title: match.title,
            company: match.company,
            location: match.location,
            city: match.city ?? null,
            state: match.state ?? null,
            country: match.country ?? null,
            apply_url: match.apply_url,
            job_category: match.job_category ?? null,
            job_type: match.job_type ?? null,
            work_mode: match.work_mode ?? null,
            posted_at: match.posted_at ?? null,
            is_active: true,
          }));
          setSavedOnlyHonored(
            !savedOnly || jobsFromMatches.every((job) => savedJobIdsRef.current.has(job.id))
          );
          setClientJobs(jobsFromMatches);
          setPageScores(new Map(data.matches.map((m) => [m.job_id, m.match_percentage])));
          setClientTotal(data.total);
        }
      } catch {
        if (ignore) return;
        setClientJobs([]);
        setClientTotal(0);
        setListError('Unable to load resume matches. Please try matching again.');
      } finally {
        if (!ignore) {
          setSettledQueryKey(matchedQueryKey);
          setIsLoading(false);
        }
      }
    };

    loadMatchedJobs();
    return () => {
      ignore = true;
    };
  }, [
    matched,
    matchedQueryKey,
    isMatchStateLoading,
    sessionId,
    currentPage,
    searchQuery,
    company,
    location,
    category,
    jobType,
    workMode,
    postedWithin,
    savedOnly,
    clearMatches,
  ]);

  useEffect(() => {
    loadMoreGeneration.current += 1;
    setIsLoadingMore(false);
    if (matched) return;
    setAppendedJobs([]);
    setLastLoadedPage(currentPage);
    setListError(null);
  }, [
    matched,
    currentPage,
    searchQuery,
    company,
    location,
    category,
    jobType,
    workMode,
    postedWithin,
    savedOnly,
  ]);

  const handleLoadMore = useCallback(async () => {
    if (matched || isLoadingMore) return;

    const nextPage = lastLoadedPage + 1;
    if (nextPage > totalPagesComputed) return;

    const generation = loadMoreGeneration.current;
    setIsLoadingMore(true);
    setListError(null);
    try {
      const result = await fetchJobPage({
        page: nextPage,
        page_size: DEFAULT_PAGE_SIZE,
        search: searchQuery,
        company,
        location,
        category,
        job_type: jobType,
        work_mode: workMode,
        posted_within: postedWithin,
        saved_only: savedOnly ? '1' : undefined,
      });

      if (generation !== loadMoreGeneration.current) return;

      if (!result.ok) {
        setListError(result.error);
        return;
      }
      const data = result.data;

      setAppendedJobs((prev) => {
        const existingIds = new Set([
          ...(serverJobs || []).map((job) => job.id),
          ...prev.map((job) => job.id),
        ]);
        const fresh = data.items.filter((job) => !existingIds.has(job.id));
        return [...prev, ...fresh];
      });
      setLastLoadedPage(nextPage);
    } catch {
      if (generation !== loadMoreGeneration.current) return;
      setListError('Unable to load more jobs. Check your connection and try again.');
    } finally {
      // A stale request must not clear the flag of a newer in-flight request;
      // the filter-change effect already reset it for the stale one.
      if (generation === loadMoreGeneration.current) setIsLoadingMore(false);
    }
  }, [
    matched,
    isLoadingMore,
    lastLoadedPage,
    totalPagesComputed,
    searchQuery,
    company,
    location,
    category,
    jobType,
    workMode,
    postedWithin,
    savedOnly,
    serverJobs,
  ]);

  const isCurrentMatchedQuery = matchedQueryKey !== null && settledQueryKey === matchedQueryKey;

  return {
    jobs,
    pageScores,
    total,
    totalPagesComputed,
    hasMore,
    isLoading: matched ? isMatchStateLoading || isLoading || !isCurrentMatchedQuery : false,
    isLoadingMore,
    listError,
    handleLoadMore,
  };
}
