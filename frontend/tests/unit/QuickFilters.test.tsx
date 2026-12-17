import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QuickFilters, buildQuickFilters } from '@/components/toolbar/QuickFilters';

afterEach(() => {
  cleanup();
});

describe('QuickFilters', () => {
  it('exposes each filter as a toggle with its pressed state', async () => {
    const onToggle = vi.fn();
    const user = userEvent.setup();
    render(
      <QuickFilters
        items={[
          { id: 'internship', label: 'Internship', isActive: true, onToggle },
          { id: 'remote', label: 'Remote', isActive: false, onToggle: vi.fn() },
        ]}
      />
    );

    const group = screen.getByRole('group', { name: 'Quick filters' });
    expect(group).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Internship' })).toHaveAttribute(
      'aria-pressed',
      'true'
    );
    expect(screen.getByRole('button', { name: 'Remote' })).toHaveAttribute('aria-pressed', 'false');

    await user.click(screen.getByRole('button', { name: 'Internship' }));
    expect(onToggle).toHaveBeenCalledOnce();
  });
});

describe('buildQuickFilters', () => {
  const build = (state: { jobTypes?: string[]; workModes?: string[]; postedWithin?: string }) => {
    const onMultiSelectChange = vi.fn();
    const onFilterChange = vi.fn();
    const items = buildQuickFilters({
      jobTypes: state.jobTypes ?? [],
      workModes: state.workModes ?? [],
      postedWithin: state.postedWithin ?? '',
      onMultiSelectChange,
      onFilterChange,
    });
    const byId = (id: string) => items.find((item) => item.id === id)!;
    return { byId, onMultiSelectChange, onFilterChange };
  };

  it('adds a job type next to the ones already selected', () => {
    const { byId, onMultiSelectChange } = build({ jobTypes: ['full-time'] });

    expect(byId('internship').isActive).toBe(false);
    byId('internship').onToggle();
    expect(onMultiSelectChange).toHaveBeenCalledWith('job_type', ['full-time', 'internship']);
  });

  it('removes only the toggled value', () => {
    const { byId, onMultiSelectChange } = build({ workModes: ['remote', 'hybrid'] });

    expect(byId('remote').isActive).toBe(true);
    byId('remote').onToggle();
    expect(onMultiSelectChange).toHaveBeenCalledWith('work_mode', ['hybrid']);
  });

  it('sets and clears the past-week date filter', () => {
    const off = build({ postedWithin: '30d' });
    expect(off.byId('past-week').isActive).toBe(false);
    off.byId('past-week').onToggle();
    expect(off.onFilterChange).toHaveBeenCalledWith('posted_within', '7d');

    const on = build({ postedWithin: '7d' });
    expect(on.byId('past-week').isActive).toBe(true);
    on.byId('past-week').onToggle();
    expect(on.onFilterChange).toHaveBeenCalledWith('posted_within', '');
  });
});
