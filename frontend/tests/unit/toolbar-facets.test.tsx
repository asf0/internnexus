import { act, cleanup, render, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { LOCAL_STORAGE_KEYS, SESSION_STORAGE_KEYS } from '@/lib/constants';

const mocks = vi.hoisted(() => ({
  query: 'matched=true',
  router: { push: vi.fn(), replace: vi.fn() },
  fetchMatchFacets: vi.fn(),
  matchProfileResume: vi.fn(),
  panel: vi.fn(),
  resume: vi.fn(),
}));
vi.mock('next/navigation', () => ({
  useRouter: () => mocks.router,
  useSearchParams: () => new URLSearchParams(mocks.query),
}));
vi.mock('@/app/actions/match', () => ({
  fetchMatchFacets: mocks.fetchMatchFacets,
  matchProfileResume: mocks.matchProfileResume,
  matchResume: vi.fn(),
}));
vi.mock('@/components/toolbar/FilterPanel', () => ({
  FilterPanel: (props: unknown) => {
    mocks.panel(props);
    return null;
  },
}));
vi.mock('@/components/toolbar/ResumePanel', () => ({
  ResumePanel: (props: unknown) => {
    mocks.resume(props);
    return null;
  },
}));

import Toolbar from '@/components/toolbar/Toolbar';

const facets = (company: string) => ({ companies: [{ value: company }] });
const panel = () => mocks.panel.mock.lastCall![0];

/** One pending request per call, resolved by hand to control the order. */
function deferRequests() {
  const resolvers: ((value: unknown) => void)[] = [];
  mocks.fetchMatchFacets.mockImplementation(() => new Promise((r) => resolvers.push(r)));
  return (index: number, value: unknown) => act(async () => resolvers[index](value));
}

describe('match-mode facets', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.query = 'matched=true';
    sessionStorage.setItem(SESSION_STORAGE_KEYS.MATCH_SESSION, 's-1');
  });
  afterEach(() => {
    cleanup();
    sessionStorage.clear();
    localStorage.removeItem(LOCAL_STORAGE_KEYS.MATCH_SCORES);
  });

  it('loads them after a reload, once the stored session is known', async () => {
    mocks.fetchMatchFacets.mockResolvedValue(facets('Acme'));
    render(<Toolbar locations={[]} />);

    await waitFor(() => expect(panel().facets).toEqual(facets('Acme')));
    expect(mocks.fetchMatchFacets).toHaveBeenCalledTimes(1);
  });

  it('reloads them for a second match, whose answer wins over the first', async () => {
    const resolve = deferRequests();
    render(<Toolbar locations={[]} />);
    await waitFor(() => expect(mocks.fetchMatchFacets).toHaveBeenCalledTimes(1));

    mocks.matchProfileResume.mockResolvedValue({
      matches: [{ job_id: 'j', match_percentage: 90 }],
      session_id: 's-2',
    });
    await act(() => mocks.resume.mock.lastCall![0].onProfileResumeMatch());
    await waitFor(() => expect(mocks.fetchMatchFacets).toHaveBeenCalledTimes(2));
    expect(mocks.fetchMatchFacets.mock.calls[1][0]).toBe('s-2');

    await resolve(1, facets('New'));
    await resolve(0, facets('Old'));
    expect(panel()).toMatchObject({ facets: facets('New'), isLoadingFacets: false });
  });

  it('drops an answer that arrives after match mode ended', async () => {
    const resolve = deferRequests();
    const view = render(<Toolbar locations={[]} />);
    await waitFor(() => expect(mocks.fetchMatchFacets).toHaveBeenCalledTimes(1));

    mocks.query = '';
    view.rerender(<Toolbar locations={[]} />);
    await resolve(0, facets('Old'));

    expect(panel()).toMatchObject({ facets: null, isLoadingFacets: false });
  });

  it('forwards saved_only=true to fetchMatchFacets when saved_only=1 is active', async () => {
    mocks.query = 'matched=true&saved_only=1';
    mocks.fetchMatchFacets.mockResolvedValue(facets('SavedCo'));
    render(<Toolbar locations={[]} />);

    await waitFor(() => expect(panel().facets).toEqual(facets('SavedCo')));
    expect(mocks.fetchMatchFacets).toHaveBeenCalledWith(
      's-1',
      expect.objectContaining({ saved_only: 'true' })
    );
  });
});
