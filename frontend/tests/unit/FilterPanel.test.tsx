import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { MatchFacetsResponse } from '@/lib/types/job';

const mocks = vi.hoisted(() => ({ fetchCompanyFilterOptions: vi.fn() }));
vi.mock('@/app/actions/jobs', () => mocks);

import { FilterPanel } from '@/components/toolbar/FilterPanel';

const facet = (value: string) => ({ value, label: value, count: 1 });
const facets: MatchFacetsResponse = {
  companies: [facet('Zeta'), facet('Acme')],
  categories: [facet('software_engineering'), facet('data_science')],
  job_types: [facet('full_time'), facet('internship'), facet('full-time'), facet('part_time')],
  work_modes: [facet('on_site'), facet('remote')],
  locations: [],
  total_matches: 4,
};

function renderPanel(overrides: Partial<Parameters<typeof FilterPanel>[0]> = {}) {
  const onMultiSelectChange = vi.fn();
  const props = {
    isOpen: true,
    isLoadingFacets: false,
    isMatched: false,
    facets: null,
    locations: [],
    categories: [],
    currentCompanies: [],
    currentLocations: [],
    currentCategories: [],
    currentJobTypes: [],
    currentWorkModes: [],
    currentPostedWithin: '',
    currentSavedOnly: false,
    isAuthenticated: true,
    onMultiSelectChange,
    onFilterChange: vi.fn(),
    ...overrides,
  };
  const view = render(<FilterPanel {...props} />);
  const rerender = (next: object) => view.rerender(<FilterPanel {...props} {...next} />);
  return { onMultiSelectChange, rerender };
}

const rows = () => screen.getAllByRole('menuitemcheckbox').map((row) => row.textContent);

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('FilterPanel in match mode', () => {
  it('offers each job type once, in the form the URL and /jobs use', async () => {
    const user = userEvent.setup();
    const { onMultiSelectChange } = renderPanel({
      isMatched: true,
      facets,
      currentJobTypes: ['part-time'],
    });

    await user.click(screen.getByRole('button', { name: 'Job Type' }));
    expect(rows()).toEqual(['Part-time', 'Full-time', 'Internship']);

    await user.click(screen.getByRole('menuitemcheckbox', { name: 'Full-time' }));
    expect(onMultiSelectChange).toHaveBeenCalledWith('job_type', ['part-time', 'full-time']);
  });

  it('sends work modes in the same form', async () => {
    const user = userEvent.setup();
    const { onMultiSelectChange } = renderPanel({ isMatched: true, facets });

    await user.click(screen.getByRole('button', { name: 'Work Mode' }));
    await user.click(screen.getByRole('menuitemcheckbox', { name: 'On-site' }));

    expect(onMultiSelectChange).toHaveBeenCalledWith('work_mode', ['on-site']);
  });

  it('lists companies and categories by label', async () => {
    const user = userEvent.setup();
    renderPanel({ isMatched: true, facets });

    await user.click(screen.getByRole('button', { name: 'Company' }));
    expect(rows()).toEqual(['Acme', 'Zeta']);
    await user.click(screen.getByRole('button', { name: 'Category' }));
    expect(rows()[0]).toMatch(/^Data/);
  });
});

describe('FilterPanel company list', () => {
  it('sorts the catalogue once, not on every render', async () => {
    const companies = Array.from({ length: 2000 }, (_, i) => `Company ${(i * 7) % 2000}`);
    mocks.fetchCompanyFilterOptions.mockResolvedValue(companies);
    const user = userEvent.setup();
    const { rerender } = renderPanel();
    await user.click(screen.getByRole('button', { name: 'Company' }));
    expect(await screen.findByText(/keep typing/i)).toBeInTheDocument();

    const compare = vi.spyOn(String.prototype, 'localeCompare');
    rerender({ currentPostedWithin: '7d' });
    // Selecting a company moves it to the top without sorting the rest again.
    rerender({ currentCompanies: ['Company 1999'] });

    expect(rows()[0]).toBe('Company 1999');
    expect(compare).not.toHaveBeenCalled();
  });

  it('clears company loading state when switched to matched mode mid-fetch', async () => {
    mocks.fetchCompanyFilterOptions.mockReturnValue(new Promise(() => {}));
    const user = userEvent.setup();
    const { rerender } = renderPanel({ isMatched: false });

    rerender({ isMatched: true, facets: { ...facets, companies: [] } });

    await user.click(screen.getByRole('button', { name: 'Company' }));
    expect(screen.getByText('No results found')).toBeInTheDocument();
    expect(screen.queryByText('Loading...')).not.toBeInTheDocument();
  });
});
