import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { JobSummary } from '@/lib/types/job';

const router = vi.hoisted(() => ({ push: vi.fn(), replace: vi.fn() }));
vi.mock('next/navigation', () => ({
  useRouter: () => router,
  usePathname: () => '/',
  useSearchParams: () => new URLSearchParams(window.location.search),
}));

import { useJobSelection } from '@/components/jobs/useJobSelection';

const job = {
  id: '11111111-1111-4111-8111-111111111111',
  title: 'Frontend Intern',
  company: 'Northstar',
} as JobSummary;
const slug = 'frontend-intern-at-northstar-11111111';

describe('useJobSelection', () => {
  beforeEach(() => window.history.replaceState(null, '', '/?search=intern&page=2'));
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
    window.history.replaceState(null, '', '/');
  });

  it('opens and closes a job in the browser history, without a server navigation', () => {
    const entries = window.history.length;
    const { result, rerender } = renderHook(() => useJobSelection([job]));

    act(() => result.current.handleJobClick(job));
    rerender();
    expect(window.location.search).toBe(`?search=intern&page=2&selected=${slug}`);
    expect(result.current.selectedJob).toBe(job);

    act(() => result.current.handleClose());
    rerender();
    expect(window.location.search).toBe('?search=intern&page=2');
    expect(result.current.selectedJob).toBeNull();

    expect(window.history.length).toBe(entries + 2);
    expect(router.push).not.toHaveBeenCalled();
  });

  it('builds on the live URL, not on the one it last rendered with', () => {
    const { result } = renderHook(() => useJobSelection([job]));

    window.history.replaceState(null, '', '/?search=design');
    act(() => result.current.handleJobClick(job));

    expect(window.location.search).toBe(`?search=design&selected=${slug}`);
  });

  it('adds no history entry when the job is already open or already closed', () => {
    const { result } = renderHook(() => useJobSelection([job]));
    act(() => result.current.handleJobClick(job));
    const entries = window.history.length;

    act(() => result.current.handleJobClick(job));
    expect(window.history.length).toBe(entries);

    act(() => result.current.handleClose());
    act(() => result.current.handleClose());
    expect(window.history.length).toBe(entries + 1);
  });
});
