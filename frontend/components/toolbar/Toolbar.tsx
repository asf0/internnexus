'use client';

import { SlidersHorizontal, Upload, ChevronDown } from 'lucide-react';
import { useEffect, useRef } from 'react';
import { Button } from '@/components/ui';
import { useToolbarFilters } from './useToolbarFilters';
import { useToolbarMatch } from './useToolbarMatch';
import { SearchInput } from './SearchInput';
import { FilterPanel } from './FilterPanel';
import { ResumePanel } from './ResumePanel';
import { ActiveFilterSummary, type ActiveFilterItem } from './ActiveFilterSummary';
import { QuickFilters, buildQuickFilters } from './QuickFilters';
import { formatCategoryLabel } from '@/lib/utils';
import type { LocationItem } from '@/lib/types/job';

interface ToolbarProps {
  readonly locations: LocationItem[];
  readonly categories?: string[];
  readonly isAuthenticated?: boolean;
}

const jobTypeLabels: Record<string, string> = {
  internship: 'Internship',
  'full-time': 'Full-time',
  'part-time': 'Part-time',
};

const workModeLabels: Record<string, string> = {
  remote: 'Remote',
  hybrid: 'Hybrid',
  'on-site': 'On-site',
};

const postedWithinLabels: Record<string, string> = {
  '24h': 'Past 24 hours',
  '7d': 'Past week',
  '30d': 'Past month',
};

function findLocationLabelOrNull(items: LocationItem[], value: string): string | null {
  for (const item of items) {
    if (item.value === value) return item.label;
    if (item.children) {
      const childLabel = findLocationLabelOrNull(item.children, value);
      if (childLabel) return childLabel;
    }
  }
  return null;
}

function findLocationLabel(items: LocationItem[], value: string): string {
  return findLocationLabelOrNull(items, value) || value;
}

export default function Toolbar({
  locations,
  categories = [],
  isAuthenticated = false,
}: ToolbarProps) {
  const {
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
  } = useToolbarFilters();

  const {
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
  } = useToolbarMatch();

  useEffect(() => {
    loadFacets(debouncedFilters, isMatched);
  }, [isMatched, debouncedFilters, sessionId]);

  // The desktop job detail pane sticks below this toolbar, whose height
  // changes with the filter panel and active filters: publish it.
  const toolbarRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const toolbar = toolbarRef.current;
    if (!toolbar || typeof ResizeObserver === 'undefined') return;
    const root = document.documentElement;
    const publishHeight = () =>
      root.style.setProperty('--toolbar-height', `${toolbar.offsetHeight}px`);
    publishHeight();
    const observer = new ResizeObserver(publishHeight);
    observer.observe(toolbar);
    return () => {
      observer.disconnect();
      root.style.removeProperty('--toolbar-height');
    };
  }, []);

  const withoutValue = (values: string[], value: string) =>
    values.filter((candidate) => candidate !== value);
  const quickFilters = buildQuickFilters({
    jobTypes: currentJobTypes,
    workModes: currentWorkModes,
    postedWithin: currentPostedWithin,
    onMultiSelectChange: updateMultiSelect,
    onFilterChange: updateFilter,
  });
  const activeFilters: ActiveFilterItem[] = [
    ...currentCompanies.map((value) => ({
      id: `company:${value}`,
      label: `Company: ${value}`,
      onRemove: () => updateMultiSelect('company', withoutValue(currentCompanies, value)),
    })),
    ...currentLocations.map((value) => ({
      id: `location:${value}`,
      label: `Location: ${findLocationLabel(locations, value)}`,
      onRemove: () => updateMultiSelect('location', withoutValue(currentLocations, value)),
    })),
    ...currentCategories.map((value) => ({
      id: `category:${value}`,
      label: `Category: ${formatCategoryLabel(value)}`,
      onRemove: () => updateMultiSelect('category', withoutValue(currentCategories, value)),
    })),
    ...currentJobTypes.map((value) => ({
      id: `job-type:${value}`,
      label: jobTypeLabels[value] || value,
      onRemove: () => updateMultiSelect('job_type', withoutValue(currentJobTypes, value)),
    })),
    ...currentWorkModes.map((value) => ({
      id: `work-mode:${value}`,
      label: workModeLabels[value] || value,
      onRemove: () => updateMultiSelect('work_mode', withoutValue(currentWorkModes, value)),
    })),
    ...(currentPostedWithin
      ? [
          {
            id: `posted:${currentPostedWithin}`,
            label: postedWithinLabels[currentPostedWithin] || currentPostedWithin,
            onRemove: () => updateFilter('posted_within', ''),
          },
        ]
      : []),
    ...(currentSavedOnly
      ? [
          {
            id: 'saved-only',
            label: 'Saved jobs',
            onRemove: () => updateFilter('saved_only', ''),
          },
        ]
      : []),
    ...(isMatched
      ? [
          {
            id: 'matched',
            label: 'Resume matches',
            onRemove: clearMatches,
          },
        ]
      : []),
  ];

  return (
    // Sticky from sm up only: on phones the stacked controls would cover too
    // much of the screen, and job details open in a modal there anyway.
    <div
      ref={toolbarRef}
      className="bg-canvas/90 relative z-50 -mx-4 space-y-3 px-4 py-3 backdrop-blur-md sm:sticky sm:top-0 sm:-mx-6 sm:px-6 lg:-mx-8 lg:px-8"
    >
      <div className="relative flex flex-col gap-3 sm:flex-row sm:items-center">
        <SearchInput
          value={searchInput}
          onChange={setSearchInput}
          onSubmit={() => updateFilter('search', searchInput)}
          onClear={() => {
            setSearchInput('');
            updateFilter('search', '');
          }}
          showFilters={showFilters}
        />

        <div className="flex gap-3">
          <Button
            variant="secondary"
            onClick={() => setShowFilters(!showFilters)}
            aria-expanded={showFilters}
            className="aria-expanded:border-border-strong aria-expanded:bg-surface-subtle aria-expanded:text-foreground flex flex-1 items-center gap-2 sm:flex-none"
          >
            <SlidersHorizontal className="h-4 w-4" />
            <span>Filters</span>
            {activeFilterCount > 0 && (
              <span className="bg-accent text-on-accent flex h-5 min-w-5 items-center justify-center rounded-full px-1 text-xs">
                {activeFilterCount}
              </span>
            )}
            <ChevronDown
              className={`h-4 w-4 transition-transform ${showFilters ? 'rotate-180' : ''}`}
            />
          </Button>

          <Button
            variant="secondary"
            onClick={() => setShowResume(!showResume)}
            aria-expanded={showResume}
            className="aria-expanded:border-border-strong aria-expanded:bg-surface-subtle aria-expanded:text-foreground flex flex-1 items-center gap-2 sm:flex-none"
          >
            <Upload className="h-4 w-4" aria-hidden="true" />
            <span>Match resume</span>
            {isMatched && (
              <>
                <span className="bg-accent h-2 w-2 rounded-full" aria-hidden="true" />
                <span className="sr-only">(active)</span>
              </>
            )}
          </Button>
        </div>
      </div>

      <QuickFilters items={quickFilters} />

      {!showFilters && <ActiveFilterSummary items={activeFilters} onClearAll={clearFilters} />}

      <FilterPanel
        isOpen={showFilters}
        isLoadingFacets={isLoadingFacets}
        isMatched={isMatched}
        facets={facets}
        locations={locations}
        categories={categories}
        currentCompanies={currentCompanies}
        currentLocations={currentLocations}
        currentCategories={currentCategories}
        currentJobTypes={currentJobTypes}
        currentWorkModes={currentWorkModes}
        currentPostedWithin={currentPostedWithin}
        currentSavedOnly={currentSavedOnly}
        isAuthenticated={isAuthenticated}
        onMultiSelectChange={updateMultiSelect}
        onFilterChange={updateFilter}
      />

      <ResumePanel
        isOpen={showResume}
        isAuthenticated={isAuthenticated}
        isMatching={isMatching}
        isMatched={isMatched}
        matchResult={matchResult}
        onProfileResumeMatch={handleProfileResumeMatch}
        onResumeFormSubmit={handleResumeFormSubmit}
        onClearMatches={clearMatches}
      />

      {/* Absolute, so it never changes the toolbar height (the detail pane follows it). */}
      {isPending && (
        <output className="text-foreground-muted absolute right-4 bottom-0.5 text-xs sm:right-6 lg:right-8">
          Updating...
        </output>
      )}
    </div>
  );
}
