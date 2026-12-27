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

  describe('matched + saved only', () => {
    const matchRow = (id: string) => ({
      job_id: id,
      title: id,
      company: 'c',
      location: 'l',
      apply_url: 'https://e.com',
    });
    const page = (ids: string[], total: number) => ({
      matches: ids.map(matchRow),
      total,
      session_id: 's',
      page: 1,
      page_size: 20,
      total_pages: Math.ceil(total / 20),
    });
    const matchedProps = { ...base, matched: true, sessionId: 's' };

    it('asks the backend for saved matches and uses its total for pagination', async () => {
      mocks.params = new URLSearchParams('saved_only=1');
      mocks.fetchMatchPage.mockResolvedValue(page(['a', 'b'], 45));

      const { result } = renderHook(() =>
        useJobListData({ ...matchedProps, savedJobIds: new Set(['a', 'b', 'c']) })
      );

      await waitFor(() => expect(result.current.jobs).toHaveLength(2));
      expect(mocks.fetchMatchPage).toHaveBeenCalledWith(
        's',
        1,
        20,
        expect.objectContaining({ saved_only: 'true' })
      );
      expect(result.current.total).toBe(45);
      expect(result.current.totalPagesComputed).toBe(3);
    });

    it('does not send saved_only when the toggle is off', async () => {
      mocks.fetchMatchPage.mockResolvedValue(page(['a'], 1));

      renderHook(() => useJobListData(matchedProps));

      await waitFor(() => expect(mocks.fetchMatchPage).toHaveBeenCalled());
      expect(mocks.fetchMatchPage.mock.calls[0]![3].saved_only).toBeUndefined();
    });

    it('refetches when the toggle changes', async () => {
      mocks.fetchMatchPage.mockResolvedValue(page(['a'], 1));
      const saved = new Set(['a']);
      const { rerender } = renderHook(() =>
        useJobListData({ ...matchedProps, savedJobIds: saved })
      );
      await waitFor(() => expect(mocks.fetchMatchPage).toHaveBeenCalledTimes(1));

      mocks.params = new URLSearchParams('saved_only=1');
      rerender();

      await waitFor(() => expect(mocks.fetchMatchPage).toHaveBeenCalledTimes(2));
      expect(mocks.fetchMatchPage.mock.calls[1]![3].saved_only).toBe('true');
    });

    it('does not refetch the matched page when a job is saved or unsaved', async () => {
      mocks.fetchMatchPage.mockResolvedValue(page(['a', 'b'], 2));
      let saved = new Set(['a']);
      const { result, rerender } = renderHook(() =>
        useJobListData({ ...matchedProps, savedJobIds: saved })
      );
      await waitFor(() => expect(result.current.jobs).toHaveLength(2));

      saved = new Set(['a', 'b']);
      rerender();
      saved = new Set<string>();
      rerender();

      expect(mocks.fetchMatchPage).toHaveBeenCalledTimes(1);
      expect(result.current.jobs).toHaveLength(2);
    });

    it('keeps a card and the server total after an unsave in saved-only mode', async () => {
      mocks.params = new URLSearchParams('saved_only=1');
      mocks.fetchMatchPage.mockResolvedValue(page(['a', 'b'], 45));
      let saved = new Set(['a', 'b']);
      const { result, rerender } = renderHook(() =>
        useJobListData({ ...matchedProps, savedJobIds: saved })
      );
      await waitFor(() => expect(result.current.jobs).toHaveLength(2));

      saved = new Set(['a']);
      rerender();

      expect(mocks.fetchMatchPage).toHaveBeenCalledTimes(1);
      expect(result.current.jobs.map((j: { id: string }) => j.id)).toEqual(['a', 'b']);
      expect(result.current.total).toBe(45);
    });

    it('falls back to the page-local filter when the backend ignored saved_only', async () => {
      mocks.params = new URLSearchParams('saved_only=1');
      mocks.fetchMatchPage.mockResolvedValue(page(['a', 'b', 'c'], 45));

      const { result } = renderHook(() =>
        useJobListData({ ...matchedProps, savedJobIds: new Set(['b']) })
      );

      await waitFor(() =>
        expect(result.current.jobs.map((j: { id: string }) => j.id)).toEqual(['b'])
      );
      expect(result.current.total).toBe(1);
      expect(result.current.totalPagesComputed).toBe(1);
    });
  });

  it('sets hasMore=false on the last page even when jobs.length < serverTotal', () => {
    const { result } = renderHook(() =>
      useJobListData({
        ...base,
        serverJobs: [job('last-1')],
        serverTotal: 50,
        serverTotalPages: 3,
        currentPage: 3,
      })
    );

    expect(result.current.hasMore).toBe(false);
  });

  it('reports isLoading=true immediately when transitioning matched from false to true', () => {
    mocks.fetchMatchPage.mockReturnValue(new Promise(() => {}));

    const { result, rerender } = renderHook(
      ({ matched, isMatchStateLoading, sessionId }) =>
        useJobListData({ ...base, matched, isMatchStateLoading, sessionId }),
      {
        initialProps: {
          matched: false,
          isMatchStateLoading: false,
          sessionId: null as string | null,
        },
      }
    );

    expect(result.current.isLoading).toBe(false);

    rerender({ matched: true, isMatchStateLoading: true, sessionId: null });
    expect(result.current.isLoading).toBe(true);

    rerender({ matched: true, isMatchStateLoading: false, sessionId: 's' });
    expect(result.current.isLoading).toBe(true);
  });
});
