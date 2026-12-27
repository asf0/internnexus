'use client';

import { useEffect, useMemo, useState } from 'react';
import { MultiSelect, LocationSelect } from '@/components/common';
import { SingleSelect } from '@/components/ui';
import { formatCategoryLabel } from '@/lib/utils';
import { fetchCompanyFilterOptions } from '@/app/actions/jobs';
import type { FacetItem, MatchFacetsResponse, LocationItem } from '@/lib/types/job';

interface FilterPanelProps {
  readonly isOpen: boolean;
  readonly isLoadingFacets: boolean;
  readonly isMatched: boolean;
  readonly facets: MatchFacetsResponse | null;
  readonly locations: LocationItem[];
  readonly categories: string[];
  readonly currentCompanies: string[];
  readonly currentLocations: string[];
  readonly currentCategories: string[];
  readonly currentJobTypes: string[];
  readonly currentWorkModes: string[];
  readonly currentPostedWithin: string;
  readonly currentSavedOnly: boolean;
  readonly isAuthenticated: boolean;
  readonly onMultiSelectChange: (key: string, values: string[]) => void;
  readonly onFilterChange: (key: string, value: string) => void;
}

const jobTypes = ['internship', 'full-time', 'part-time'];
const workModes = ['remote', 'hybrid', 'on-site'];

const jobTypeLabelMap: Record<string, string> = {
  internship: 'Internship',
  'full-time': 'Full-time',
  'part-time': 'Part-time',
};

const workModeLabelMap: Record<string, string> = {
  remote: 'Remote',
  hybrid: 'Hybrid',
  'on-site': 'On-site',
};

const postedWithinOptions = [
  { value: '24h', label: 'Past 24 hours' },
  { value: '7d', label: 'Past week' },
  { value: '30d', label: 'Past month' },
];

/** Facets carry the stored form (`full_time`); the URL and /jobs use `full-time`. */
function toUrlValues(facets: FacetItem[]): string[] {
  return [...new Set(facets.map((facet) => facet.value.replaceAll('_', '-')))];
}

export function FilterPanel({
  isOpen,
  isLoadingFacets,
  isMatched,
  facets,
  locations,
  categories,
  currentCompanies,
  currentLocations,
  currentCategories,
  currentJobTypes,
  currentWorkModes,
  currentPostedWithin,
  currentSavedOnly,
  isAuthenticated,
  onMultiSelectChange,
  onFilterChange,
}: FilterPanelProps) {
  const [companyOptions, setCompanyOptions] = useState<string[]>([]);
  const [isLoadingCompanies, setIsLoadingCompanies] = useState(false);

  useEffect(() => {
    if (!isOpen || isMatched || companyOptions.length > 0) return;
    let cancelled = false;
    setIsLoadingCompanies(true);
    fetchCompanyFilterOptions()
      .then((options) => {
        if (!cancelled) setCompanyOptions(options);
      })
      .catch(() => {
        // Leave the list empty; the select renders its own empty state.
      })
      .finally(() => {
        if (!cancelled) setIsLoadingCompanies(false);
      });
    return () => {
      cancelled = true;
      setIsLoadingCompanies(false);
    };
  }, [isOpen, isMatched, companyOptions.length]);

  // Stable references, so MultiSelect sorts each list once rather than on every
  // render. It orders them by label itself.
  const matchFacets = isMatched ? facets : null;
  const companies = useMemo(
    () => matchFacets?.companies.map((f) => f.value) ?? companyOptions,
    [matchFacets, companyOptions]
  );
  const categoryValues = useMemo(
    () => matchFacets?.categories.map((f) => f.value) ?? categories,
    [matchFacets, categories]
  );
  const categoryLabels = useMemo(
    () => Object.fromEntries(categoryValues.map((c) => [c, formatCategoryLabel(c)])),
    [categoryValues]
  );
  const jobTypeValues = useMemo(
    () => (matchFacets ? toUrlValues(matchFacets.job_types) : jobTypes),
    [matchFacets]
  );
  const workModeValues = useMemo(
    () => (matchFacets ? toUrlValues(matchFacets.work_modes) : workModes),
    [matchFacets]
  );

  if (!isOpen) return null;

  return (
    <div className="border-border bg-surface text-foreground rounded-lg border px-3 py-2 text-sm">
      {isLoadingFacets && (
        <div className="text-foreground-muted mb-2 text-xs">Loading filter options...</div>
      )}
      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
        <MultiSelect
          options={companies}
          selected={currentCompanies}
          onChange={(values) => onMultiSelectChange('company', values)}
          placeholder="Company"
          disabled={isMatched && isLoadingFacets}
          loading={!isMatched && isLoadingCompanies}
        />

        <LocationSelect
          locations={isMatched && facets ? facets.locations : locations}
          selected={currentLocations}
          onChange={(values: string[]) => onMultiSelectChange('location', values)}
          placeholder="Location"
          disabled={isMatched && isLoadingFacets}
        />

        <MultiSelect
          options={categoryValues}
          selected={currentCategories}
          onChange={(values) => onMultiSelectChange('category', values)}
          placeholder="Category"
          labelMap={categoryLabels}
          disabled={isMatched && isLoadingFacets}
        />

        <MultiSelect
          options={jobTypeValues}
          selected={currentJobTypes}
          onChange={(values) => onMultiSelectChange('job_type', values)}
          placeholder="Job Type"
          labelMap={jobTypeLabelMap}
          disabled={isMatched && isLoadingFacets}
        />

        <MultiSelect
          options={workModeValues}
          selected={currentWorkModes}
          onChange={(values) => onMultiSelectChange('work_mode', values)}
          placeholder="Work Mode"
          labelMap={workModeLabelMap}
          disabled={isMatched && isLoadingFacets}
        />

        <SingleSelect
          options={postedWithinOptions}
          value={currentPostedWithin}
          onChange={(value) => onFilterChange('posted_within', value)}
          placeholder="Date Posted"
        />

        <label className="border-border text-foreground-secondary flex min-h-11 items-center gap-2 rounded-lg border px-3 text-sm">
          <input
            type="checkbox"
            checked={currentSavedOnly}
            disabled={!isAuthenticated}
            onChange={(event) => onFilterChange('saved_only', event.target.checked ? '1' : '')}
            className="h-4 w-4"
          />
          <span>Saved Jobs</span>
          {!isAuthenticated && <span className="text-foreground-muted text-xs">(sign in)</span>}
        </label>
      </div>
    </div>
  );
}
