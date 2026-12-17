'use client';

import { Check } from 'lucide-react';

export interface QuickFilterItem {
  readonly id: string;
  readonly label: string;
  readonly isActive: boolean;
  readonly onToggle: () => void;
}

interface QuickFilterState {
  readonly jobTypes: string[];
  readonly workModes: string[];
  readonly postedWithin: string;
  readonly onMultiSelectChange: (key: string, values: string[]) => void;
  readonly onFilterChange: (key: string, value: string) => void;
}

/** The quick toggles, wired to the same URL filters as the filter panel. */
export function buildQuickFilters({
  jobTypes,
  workModes,
  postedWithin,
  onMultiSelectChange,
  onFilterChange,
}: QuickFilterState): QuickFilterItem[] {
  const toggle = (key: string, values: string[], value: string) =>
    onMultiSelectChange(
      key,
      values.includes(value) ? values.filter((v) => v !== value) : [...values, value]
    );

  return [
    {
      id: 'internship',
      label: 'Internship',
      isActive: jobTypes.includes('internship'),
      onToggle: () => toggle('job_type', jobTypes, 'internship'),
    },
    {
      id: 'full-time',
      label: 'Full-time',
      isActive: jobTypes.includes('full-time'),
      onToggle: () => toggle('job_type', jobTypes, 'full-time'),
    },
    {
      id: 'remote',
      label: 'Remote',
      isActive: workModes.includes('remote'),
      onToggle: () => toggle('work_mode', workModes, 'remote'),
    },
    {
      id: 'past-week',
      label: 'Past week',
      isActive: postedWithin === '7d',
      onToggle: () => onFilterChange('posted_within', postedWithin === '7d' ? '' : '7d'),
    },
  ];
}

interface QuickFiltersProps {
  readonly items: QuickFilterItem[];
}

/** One-tap toggles for the filters people reach for most. */
export function QuickFilters({ items }: QuickFiltersProps) {
  return (
    <div role="group" aria-label="Quick filters" className="flex flex-wrap items-center gap-2">
      {items.map((item) => (
        <button
          key={item.id}
          type="button"
          aria-pressed={item.isActive}
          onClick={item.onToggle}
          className={`focus-visible:ring-focus-ring inline-flex min-h-9 items-center gap-1.5 rounded-full border px-3 text-sm font-medium transition-colors focus-visible:ring-2 focus-visible:outline-none ${
            item.isActive
              ? 'border-accent bg-accent/10 text-accent'
              : 'border-border bg-surface text-foreground-secondary hover:border-border-strong hover:text-foreground'
          }`}
        >
          {item.isActive && <Check className="h-3.5 w-3.5" aria-hidden="true" />}
          {item.label}
        </button>
      ))}
    </div>
  );
}
