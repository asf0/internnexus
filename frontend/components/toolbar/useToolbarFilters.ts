'use client';

import {
  useCallback,
  useEffect,
  useMemo,
  useReducer,
  useRef,
  useState,
  useTransition,
} from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { useDebounce } from 'use-debounce';

const CONTROLLED_KEYS = [
  'search',
  'company',
  'location',
  'category',
  'job_type',
  'work_mode',
  'posted_within',
  'saved_only',
  'matched',
] as const;

type ToolbarFilterKey = (typeof CONTROLLED_KEYS)[number];

type ToolbarFilterDraft = Record<ToolbarFilterKey, string>;

type SearchParamReader = {
  get(name: string): string | null;
};

function draftFromSearchParams(searchParams: SearchParamReader): ToolbarFilterDraft {
  return {
    search: searchParams.get('search') || '',
    company: searchParams.get('company') || '',
    location: searchParams.get('location') || '',
    category: searchParams.get('category') || '',
    job_type: searchParams.get('job_type') || '',
    work_mode: searchParams.get('work_mode') || '',
    posted_within: searchParams.get('posted_within') || '',
    saved_only: searchParams.get('saved_only') || '',
    matched: searchParams.get('matched') || '',
  };
}

function isToolbarFilterKey(key: string): key is ToolbarFilterKey {
  return (CONTROLLED_KEYS as readonly string[]).includes(key);
}

function draftsEqual(a: ToolbarFilterDraft, b: ToolbarFilterDraft): boolean {
  return CONTROLLED_KEYS.every((key) => a[key] === b[key]);
}

function buildQueryStringFromDraft(draft: ToolbarFilterDraft, baseQuery: string): string {
  const params = new URLSearchParams(baseQuery);

  for (const key of CONTROLLED_KEYS) {
    params.delete(key);
  }

  for (const key of CONTROLLED_KEYS) {
    if (draft[key]) {
      params.set(key, draft[key]);
    }
  }

  params.delete('page');
  params.delete('selected');
  return params.toString();
}

export function useToolbarFilters() {
  const { replace } = useRouter();
  const searchParams = useSearchParams();
  const searchParamsString = searchParams.toString();
  const [isPending, startTransition] = useTransition();

  const initialDraft = draftFromSearchParams(searchParams);
  const [draft, setDraft] = useState<ToolbarFilterDraft>(initialDraft);
  const draftRef = useRef(initialDraft);
  const [searchInput, setSearchInputState] = useReducer(
    (_current: string, next: string) => next,
    initialDraft.search
  );
  const searchInputRef = useRef(initialDraft.search);
  const lastUrlDraftRef = useRef(initialDraft);
  // The query the toolbar last asked for, or the URL's after an outside change.
  const baseQueryRef = useRef(searchParamsString);
  const locallyPushedQueriesRef = useRef(new Set<string>());

  const [showFilters, setShowFilters] = useState(false);
  const [debouncedSearch] = useDebounce(searchInput, 400);

  const setDraftState = useCallback((nextDraft: ToolbarFilterDraft) => {
    draftRef.current = nextDraft;
    setDraft(nextDraft);
  }, []);

  const setSearchInput = useCallback((value: string) => {
    searchInputRef.current = value;
    setSearchInputState(value);
  }, []);

  const rememberLocallyPushedQuery = useCallback((queryString: string) => {
    const pendingQueries = locallyPushedQueriesRef.current;
    pendingQueries.add(queryString);

    if (pendingQueries.size > 20) {
      const oldestQuery = pendingQueries.values().next().value;
      if (oldestQuery !== undefined) {
        pendingQueries.delete(oldestQuery);
      }
    }
  }, []);

  const pushQuery = useCallback(
    (queryString: string) => {
      if (queryString === baseQueryRef.current) return;
      baseQueryRef.current = queryString;

      if (queryString === searchParamsString) {
        // Back to the current URL while another push is pending: this navigation
        // only cancels that one, so no URL change will arrive to be recognised.
        locallyPushedQueriesRef.current.clear();
      } else {
        rememberLocallyPushedQuery(queryString);
      }

      startTransition(() => {
        replace(queryString ? `/?${queryString}` : '/', { scroll: false });
      });
    },
    [replace, rememberLocallyPushedQuery, searchParamsString]
  );

  const pushDraft = useCallback(
    (nextDraft: ToolbarFilterDraft) => {
      pushQuery(buildQueryStringFromDraft(nextDraft, baseQueryRef.current));
    },
    [pushQuery]
  );

  const updateFilter = useCallback(
    (key: string, value: string) => {
      if (!isToolbarFilterKey(key)) {
        return;
      }

      const nextDraft: ToolbarFilterDraft = {
        ...draftRef.current,
        [key]: key === 'search' ? value.trim() : value,
      };

      if (key !== 'search') {
        nextDraft.search = searchInputRef.current.trim();
      }

      setDraftState(nextDraft);
      pushDraft(nextDraft);
    },
    [pushDraft, setDraftState]
  );

  const updateMultiSelect = useCallback(
    (key: string, values: string[]) => {
      updateFilter(key, values.join('|'));
    },
    [updateFilter]
  );

  useEffect(() => {
    const nextUrlDraft = draftFromSearchParams(new URLSearchParams(searchParamsString));
    const prevUrlDraft = lastUrlDraftRef.current;
    lastUrlDraftRef.current = nextUrlDraft;

    const isOwnPush = locallyPushedQueriesRef.current.has(searchParamsString);
    // An older push of ours landed while a newer one is still pending.
    if (isOwnPush && searchParamsString !== baseQueryRef.current) return;

    // Non-filter URL updates (e.g., ?selected= from clicking a job card) must
    // not wipe in-progress search input or drop pending filter transitions.
    if (!isOwnPush && draftsEqual(prevUrlDraft, nextUrlDraft)) {
      if (locallyPushedQueriesRef.current.size === 0) {
        baseQueryRef.current = searchParamsString;
      }
      return;
    }

    // Nothing is pending any more; pushes that never landed must not be
    // mistaken for ours if the visitor reaches the same URL another way.
    locallyPushedQueriesRef.current.clear();
    baseQueryRef.current = searchParamsString;
    if (isOwnPush) return;

    setDraftState(nextUrlDraft);
    setSearchInput(nextUrlDraft.search);
  }, [searchParamsString, setDraftState, setSearchInput]);

  useEffect(() => {
    // Stale: the input changed since (more typing, or the URL replaced it).
    if (debouncedSearch !== searchInputRef.current) return;

    const normalizedSearch = debouncedSearch.trim();
    if (normalizedSearch !== draftRef.current.search) {
      updateFilter('search', normalizedSearch);
    }
  }, [debouncedSearch, updateFilter]);

  const companyStr = draft.company;
  const locationStr = draft.location;
  const categoryStr = draft.category;
  const jobTypeStr = draft.job_type;
  const workModeStr = draft.work_mode;
  const currentPostedWithin = draft.posted_within;
  const currentSavedOnly = draft.saved_only === '1';
  const isMatched = draft.matched === 'true';

  const currentCompanies = useMemo(() => companyStr.split('|').filter(Boolean), [companyStr]);
  const currentLocations = useMemo(() => locationStr.split('|').filter(Boolean), [locationStr]);
  const currentCategories = useMemo(() => categoryStr.split('|').filter(Boolean), [categoryStr]);
  const currentJobTypes = useMemo(() => jobTypeStr.split('|').filter(Boolean), [jobTypeStr]);
  const currentWorkModes = useMemo(() => workModeStr.split('|').filter(Boolean), [workModeStr]);

  const filterValues = useMemo(
    () => ({
      companies: currentCompanies,
      locations: currentLocations,
      categories: currentCategories,
      jobTypes: currentJobTypes,
      workModes: currentWorkModes,
      postedWithin: currentPostedWithin,
      savedOnly: currentSavedOnly,
      search: draft.search,
    }),
    [
      currentCompanies,
      currentLocations,
      currentCategories,
      currentJobTypes,
      currentWorkModes,
      currentPostedWithin,
      currentSavedOnly,
      draft.search,
    ]
  );

  const [debouncedFilters] = useDebounce(filterValues, 300);

  const activeFilterCount = [
    currentCompanies.length > 0,
    currentLocations.length > 0,
    currentCategories.length > 0,
    currentJobTypes.length > 0,
    currentWorkModes.length > 0,
    currentPostedWithin,
    currentSavedOnly,
    isMatched,
  ].filter(Boolean).length;

  const clearFilters = useCallback(() => {
    const emptyDraft = draftFromSearchParams(new URLSearchParams());
    setSearchInput('');
    setDraftState(emptyDraft);
    pushQuery('');
  }, [pushQuery, setDraftState, setSearchInput]);

  return {
    isPending,
    showFilters,
    setShowFilters,
    searchInput,
    setSearchInput,
    currentCompanies,
    currentLocations,
    currentCategories,
    currentJobTypes,
    currentWorkModes,
    currentPostedWithin,
    currentSavedOnly,
    isMatched,
    debouncedFilters,
    activeFilterCount,
    updateFilter,
    updateMultiSelect,
    clearFilters,
  };
}
