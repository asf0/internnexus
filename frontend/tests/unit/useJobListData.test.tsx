import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  fetchMatchPage: vi.fn(),
  fetchJobPage: vi.fn(),
  params: new URLSearchParams(),
}));

vi.mock('next/navigation', () => ({ useSearchParams: () => mocks.params }));
vi.mock('@/app/actions/match', () => ({ fetchMatchPage: mocks.fetchMatchPage }));
vi.mock('@/app/actions/jobs', () => ({ fetchJobPage: mocks.fetchJobPage }));

import { useJobListData } from '@/components/jobs/useJobListData';

const job = (id: string) => ({ id, title: id, company: 'c', apply_url: 'https://e.com' }) as never;
const emptySet = new Set<string>();

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

describe('useJobListData', () => {
  beforeEach(() => {
    mocks.fetchMatchPage.mockReset();
    mocks.fetchJobPage.mockReset();
    mocks.params = new URLSearchParams();
  });
  afterEach(cleanup);

  const base = {
    serverJobs: [job('s1')],
    serverTotal: 100,
    serverTotalPages: 5,
    currentPage: 1,
    matched: false,
    savedJobIds: emptySet,
    sessionId: null,
    isMatchStateLoading: false,
    clearMatches: vi.fn(),
  };

  it('drops a load-more response that resolves after the filters changed', async () => {
    const pending = deferred<unknown>();
    mocks.fetchJobPage.mockReturnValue(pending.promise);

    const { result, rerender } = renderHook(() => useJobListData(base));

    act(() => {
      void result.current.handleLoadMore();
    });
    expect(result.current.isLoadingMore).toBe(true);

    mocks.params = new URLSearchParams('search=new');
    rerender();
    await waitFor(() => expect(result.current.isLoadingMore).toBe(false));

    await act(async () => {
      pending.resolve({ ok: true, data: { items: [job('stale')], total: 1, page: 2 } });
      await pending.promise;
    });

    expect(result.current.jobs.map((j: { id: string }) => j.id)).toEqual(['s1']);
    expect(result.current.isLoadingMore).toBe(false);
  });

  it('clears matches and surfaces the error on an unauthorized match fetch', async () => {
    const clearMatches = vi.fn();
    mocks.fetchMatchPage.mockResolvedValue({
      matches: [],
      total: 0,
      error: 'Your session has expired. Please sign in again.',
      code: 'unauthorized',
    });

    const { result } = renderHook(() =>
      useJobListData({ ...base, matched: true, sessionId: 's', clearMatches })
    );

    await waitFor(() => expect(result.current.listError).toMatch(/sign in again/));
    expect(clearMatches).toHaveBeenCalled();
  });

  it('clears matches on match_expired but not on other errors', async () => {
    const clearMatches = vi.fn();
    mocks.fetchMatchPage.mockResolvedValue({
      matches: [],
      total: 0,
      error: 'Match session expired. Please upload your resume again.',
      code: 'match_expired',
    });
    const first = renderHook(() =>
      useJobListData({ ...base, matched: true, sessionId: 's', clearMatches })
    );
    await waitFor(() => expect(clearMatches).toHaveBeenCalled());
    first.unmount();

    const other = vi.fn();
    mocks.fetchMatchPage.mockResolvedValue({ matches: [], total: 0, error: 'Boom' });
    const { result } = renderHook(() =>
      useJobListData({ ...base, matched: true, sessionId: 's', clearMatches: other })
    );
    await waitFor(() => expect(result.current.listError).toBe('Boom'));
    expect(other).not.toHaveBeenCalled();
  });

  it('ignores a matched-results response that arrives after unmount/cleanup', async () => {
    const pending = deferred<unknown>();
    mocks.fetchMatchPage.mockReturnValue(pending.promise);
    const clearMatches = vi.fn();

    const { unmount } = renderHook(() =>
      useJobListData({ ...base, matched: true, sessionId: 's', clearMatches })
    );
    unmount();
    await act(async () => {
      pending.resolve({ matches: [], total: 0, error: 'x', code: 'match_expired' });
      await pending.promise;
    });
    expect(clearMatches).not.toHaveBeenCalled();
  });
});
