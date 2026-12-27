import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useToolbarFilters } from '@/components/toolbar/useToolbarFilters';

const navigation = vi.hoisted(() => ({
  replace: vi.fn(),
  query: '',
}));

vi.mock('next/navigation', () => ({
  useRouter: () => ({ replace: navigation.replace }),
  useSearchParams: () => new URLSearchParams(navigation.query),
}));

function lastReplacedParams(): URLSearchParams {
  const url = navigation.replace.mock.calls.at(-1)?.[0];
  expect(url).toBeTypeOf('string');
  return new URL(url as string, 'https://internnexus.test').searchParams;
}

describe('useToolbarFilters', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    navigation.query = '';
    navigation.replace.mockReset();
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });

  it('preserves an existing search when a filter changes', () => {
    navigation.query = 'search=python';
    const { result } = renderHook(() => useToolbarFilters());

    act(() => {
      result.current.updateMultiSelect('company', ['Stripe']);
    });

    const params = lastReplacedParams();
    expect(params.get('search')).toBe('python');
    expect(params.get('company')).toBe('Stripe');
  });

  it('preserves an existing filter when debounced search changes', () => {
    navigation.query = 'company=Stripe';
    const { result } = renderHook(() => useToolbarFilters());

    act(() => {
      result.current.setSearchInput('python');
    });

    act(() => {
      vi.advanceTimersByTime(400);
    });

    const params = lastReplacedParams();
    expect(params.get('company')).toBe('Stripe');
    expect(params.get('search')).toBe('python');
  });

  it('composes rapid search then filter changes', () => {
    const { result } = renderHook(() => useToolbarFilters());

    act(() => {
      result.current.setSearchInput('python');
      result.current.updateMultiSelect('category', ['software_engineering']);
    });

    act(() => {
      vi.advanceTimersByTime(400);
    });

    const params = lastReplacedParams();
    expect(params.get('search')).toBe('python');
    expect(params.get('category')).toBe('software_engineering');
  });

  it('composes rapid filter then search changes', () => {
    const { result } = renderHook(() => useToolbarFilters());

    act(() => {
      result.current.updateMultiSelect('company', ['Stripe']);
      result.current.setSearchInput('python');
    });

    act(() => {
      vi.advanceTimersByTime(400);
    });

    const params = lastReplacedParams();
    expect(params.get('company')).toBe('Stripe');
    expect(params.get('search')).toBe('python');
  });

  it('clears search without removing filters', () => {
    navigation.query = 'search=python&company=Stripe';
    const { result } = renderHook(() => useToolbarFilters());

    act(() => {
      result.current.updateFilter('search', '');
    });

    const params = lastReplacedParams();
    expect(params.has('search')).toBe(false);
    expect(params.get('company')).toBe('Stripe');
  });

  it('removes pagination when a filter changes', () => {
    navigation.query = 'page=3&search=python';
    const { result } = renderHook(() => useToolbarFilters());

    act(() => {
      result.current.updateMultiSelect('work_mode', ['remote']);
    });

    const params = lastReplacedParams();
    expect(params.has('page')).toBe(false);
    expect(params.get('search')).toBe('python');
    expect(params.get('work_mode')).toBe('remote');
  });

  it('preserves matched mode when ordinary filters change', () => {
    navigation.query = 'matched=true&search=python';
    const { result } = renderHook(() => useToolbarFilters());

    act(() => {
      result.current.updateMultiSelect('work_mode', ['remote']);
    });

    const params = lastReplacedParams();
    expect(params.get('matched')).toBe('true');
    expect(params.get('search')).toBe('python');
    expect(params.get('work_mode')).toBe('remote');
  });

  it('replaces the current URL without scrolling instead of adding history entries', () => {
    const { result } = renderHook(() => useToolbarFilters());

    act(() => {
      result.current.updateMultiSelect('company', ['Stripe']);
    });

    expect(navigation.replace).toHaveBeenLastCalledWith('/?company=Stripe', { scroll: false });
  });

  describe('after the URL changes from outside the toolbar', () => {
    const goTo = (query: string, rerender: () => void) => {
      navigation.query = query;
      rerender();
    };
    const wait = () => act(() => void vi.advanceTimersByTime(400));

    it('still pushes the next typed search', () => {
      const { result, rerender } = renderHook(() => useToolbarFilters());

      goTo('selected=some-job', rerender);
      wait();
      act(() => result.current.setSearchInput('python'));
      wait();

      expect(navigation.replace).toHaveBeenLastCalledWith('/?search=python', { scroll: false });
    });

    it('does not push back a search the URL just dropped', () => {
      navigation.query = 'search=python';
      const { result, rerender } = renderHook(() => useToolbarFilters());

      goTo('', rerender);
      wait();

      expect(result.current.searchInput).toBe('');
      expect(navigation.replace).not.toHaveBeenCalled();
    });

    it('follows Back after Enter was pressed on an applied search', () => {
      navigation.query = 'search=python';
      const { result, rerender } = renderHook(() => useToolbarFilters());

      act(() => result.current.updateFilter('search', 'python'));
      expect(navigation.replace).not.toHaveBeenCalled();

      goTo('search=java', rerender);
      goTo('search=python', rerender);

      expect(result.current.searchInput).toBe('python');
    });

    it('follows Back after a filter was switched on and off before the URL moved', () => {
      navigation.query = 'search=python';
      const { result, rerender } = renderHook(() => useToolbarFilters());

      act(() => result.current.updateFilter('company', 'Stripe'));
      act(() => result.current.updateFilter('company', ''));
      // The second push cancels the first navigation, so it must go out.
      expect(navigation.replace).toHaveBeenLastCalledWith('/?search=python', { scroll: false });

      goTo('search=java', rerender);
      goTo('search=python', rerender);

      expect(result.current.searchInput).toBe('python');
    });
  });

  it('keeps a newer pending filter when an older push lands first', () => {
    const { result, rerender } = renderHook(() => useToolbarFilters());

    act(() => result.current.updateFilter('company', 'Stripe'));
    act(() => result.current.updateFilter('category', 'data'));
    navigation.query = 'company=Stripe';
    rerender();
    expect(result.current.currentCategories).toEqual(['data']);

    // Going back to what just landed is a real change: `category` is pending.
    act(() => result.current.updateFilter('category', ''));
    expect(navigation.replace).toHaveBeenLastCalledWith('/?company=Stripe', { scroll: false });
  });

  it('preserves in-progress search input and pending filter pushes when ?selected= changes', () => {
    const { result, rerender } = renderHook(() => useToolbarFilters());

    act(() => result.current.setSearchInput('python'));
    navigation.query = 'selected=some-job-12345678';
    rerender();

    expect(result.current.searchInput).toBe('python');

    act(() => {
      vi.advanceTimersByTime(400);
    });
    expect(navigation.replace).toHaveBeenLastCalledWith('/?search=python', { scroll: false });
  });
});
