import { cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { LOCAL_STORAGE_KEYS, SESSION_STORAGE_KEYS } from '@/lib/constants';

const fetchMatchPage = vi.hoisted(() => vi.fn());
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => '/',
  useSearchParams: () => new URLSearchParams('matched=true&page=2'),
}));
vi.mock('@/app/actions/match', () => ({ fetchMatchPage }));
vi.mock('@/app/actions/jobs', () => ({ fetchJobPage: vi.fn(), trackJobClick: vi.fn() }));
vi.mock('@/app/actions/user', () => ({}));

import { useJobList } from '@/components/jobs/useJobList';

const none: string[] = [];

afterEach(() => {
  cleanup();
  localStorage.clear();
  sessionStorage.clear();
});

describe('useJobList match scores', () => {
  it('uses the score of the fetched page, and the stored one only as a fallback', async () => {
    sessionStorage.setItem(SESSION_STORAGE_KEYS.MATCH_SESSION, 's');
    // Storage only ever holds the first page of the original match.
    localStorage.setItem(LOCAL_STORAGE_KEYS.MATCH_SCORES, '{"stored":70,"both":60}');
    fetchMatchPage.mockResolvedValue({
      matches: [
        { job_id: 'both', match_percentage: 61 },
        { job_id: 'page-2', match_percentage: 42 },
      ],
      total: 40,
    });

    const { result } = renderHook(() =>
      useJobList({
        jobs: undefined,
        total: undefined,
        totalPages: undefined,
        currentPage: 2,
        matched: true,
        isAuthenticated: true,
        initialSavedJobIds: none,
        initialAppliedJobIds: none,
      })
    );

    await waitFor(() => expect(result.current.jobs).toHaveLength(2));
    expect(Object.fromEntries(result.current.matchScoresMap)).toEqual({
      stored: 70,
      both: 61,
      'page-2': 42,
    });
  });
});
