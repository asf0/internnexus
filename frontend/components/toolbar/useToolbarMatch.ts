'use client';

import { useState, useEffect, useRef, useTransition } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { matchProfileResume, matchResume, fetchMatchFacets } from '@/app/actions/match';
import { resumeSizeError } from '@/lib/resume-upload';
import { useMatchState } from '@/lib/hooks/useMatchState';
import { clearStoredMatch, storeMatch } from '@/lib/match-storage';
import type { MatchResponse, MatchFacetsResponse } from '@/lib/types/job';

const MATCH_FAILED_MESSAGE = 'Unable to match your resume. Please try again.';

function failedMatch(error: string): MatchResponse {
  return { matches: [], total: 0, session_id: '', page: 1, page_size: 20, total_pages: 0, error };
}

export function useToolbarMatch() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const [isPending, startTransition] = useTransition();
  const { sessionId } = useMatchState();

  const [showResume, setShowResume] = useState(false);
  const [matchResult, setMatchResult] = useState<MatchResponse | null>(null);
  const [isMatching, setIsMatching] = useState(false);
  const [facets, setFacets] = useState<MatchFacetsResponse | null>(null);
  const [isLoadingFacets, setIsLoadingFacets] = useState(false);

  // Only the newest facet request may update the state.
  const latestFacetRequest = useRef(0);
  const lastFetchedFiltersRef = useRef<string | null>(null);

  const openResumeParam = searchParams.get('open_resume') === '1';

  useEffect(() => {
    if (openResumeParam) {
      setShowResume(true);
    }
  }, [openResumeParam]);

  const loadFacets = async (
    debouncedFilters: {
      search: string;
      companies: string[];
      locations: string[];
      categories: string[];
      jobTypes: string[];
      workModes: string[];
      postedWithin: string;
      savedOnly: boolean;
    },
    isMatched: boolean
  ) => {
    if (!isMatched || !sessionId) {
      latestFacetRequest.current += 1;
      setFacets(null);
      setIsLoadingFacets(false);
      lastFetchedFiltersRef.current = null;
      return;
    }

    const filterKey = JSON.stringify({
      sessionId,
      search: debouncedFilters.search,
      company: debouncedFilters.companies.join('|'),
      location: debouncedFilters.locations.join('|'),
      category: debouncedFilters.categories.join('|'),
      job_type: debouncedFilters.jobTypes.join('|'),
      work_mode: debouncedFilters.workModes.join('|'),
      posted_within: debouncedFilters.postedWithin,
      saved_only: debouncedFilters.savedOnly ? 'true' : undefined,
    });

    if (lastFetchedFiltersRef.current === filterKey) return;

    const request = ++latestFacetRequest.current;
    lastFetchedFiltersRef.current = filterKey;
    setIsLoadingFacets(true);
    try {
      const data = await fetchMatchFacets(sessionId, {
        search: debouncedFilters.search,
        company: debouncedFilters.companies.join('|'),
        location: debouncedFilters.locations.join('|'),
        category: debouncedFilters.categories.join('|'),
        job_type: debouncedFilters.jobTypes.join('|'),
        work_mode: debouncedFilters.workModes.join('|'),
        posted_within: debouncedFilters.postedWithin,
        saved_only: debouncedFilters.savedOnly ? 'true' : undefined,
      });
      if (request === latestFacetRequest.current) setFacets(data);
    } catch {
      if (request !== latestFacetRequest.current) return;
      setFacets(null);
      lastFetchedFiltersRef.current = null;
    } finally {
      if (request === latestFacetRequest.current) setIsLoadingFacets(false);
    }
  };

  const applyMatchResponse = (response: MatchResponse) => {
    setMatchResult(response);
    const params = new URLSearchParams(searchParams.toString());

    if (response.error) {
      params.delete('matched');
      clearStoredMatch();
      params.delete('page');
      startTransition(() => {
        router.push(`/?${params.toString()}`);
      });
      return;
    }

    const matches = response.matches ?? [];
    const matchIds = matches.map((match) => match.job_id).filter(Boolean);

    if (matchIds.length > 0 && !response.session_id) {
      setMatchResult({
        ...response,
        error: 'Matches were found but the session could not be created. Please try again.',
      });
      params.delete('matched');
      clearStoredMatch();
      params.delete('page');
      startTransition(() => {
        router.push(`/?${params.toString()}`);
      });
      return;
    }

    const scoresMap: Record<string, number> = {};
    matches.forEach((match) => {
      scoresMap[match.job_id] = match.match_percentage;
    });

    if (matchIds.length > 0) {
      storeMatch(response.session_id, scoresMap);
      params.set('matched', 'true');
    } else {
      params.delete('matched');
      clearStoredMatch();
    }

    params.delete('page');
    params.delete('open_resume');
    startTransition(() => {
      router.push(`/?${params.toString()}`);
    });
  };

  const handleResumeSubmit = async (formData: FormData) => {
    const file = formData.get('resume');
    if (file instanceof File) {
      const sizeError = resumeSizeError(file);
      if (sizeError) {
        setMatchResult(failedMatch(sizeError));
        return;
      }
    }
    setIsMatching(true);
    try {
      const response = await matchResume(formData);
      applyMatchResponse(response);
    } catch {
      setMatchResult(failedMatch(MATCH_FAILED_MESSAGE));
    } finally {
      setIsMatching(false);
    }
  };

  const handleProfileResumeMatch = async () => {
    setIsMatching(true);
    try {
      const response = await matchProfileResume();
      applyMatchResponse(response);
    } catch {
      setMatchResult(failedMatch(MATCH_FAILED_MESSAGE));
    } finally {
      setIsMatching(false);
    }
  };

  const handleResumeFormSubmit = async (
    event: React.SyntheticEvent<HTMLFormElement, SubmitEvent>
  ) => {
    event.preventDefault();
    const formData = new FormData(event.currentTarget);
    await handleResumeSubmit(formData);
  };

  const clearMatches = () => {
    const params = new URLSearchParams(searchParams.toString());
    params.delete('matched');
    params.delete('page');
    clearStoredMatch();
    startTransition(() => {
      router.push(`/?${params.toString()}`);
    });
  };

  return {
    isPending,
    sessionId,
    showResume,
    setShowResume,
    matchResult,
    isMatching,
    facets,
    isLoadingFacets,
    loadFacets,
    handleProfileResumeMatch,
    handleResumeFormSubmit,
    clearMatches,
    applyMatchResponse,
  };
}
