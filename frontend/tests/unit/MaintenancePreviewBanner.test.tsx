import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, render, screen, waitFor } from '@testing-library/react';

let pathname = '/jobs';
vi.mock('next/navigation', () => ({ usePathname: () => pathname }));

import { MaintenancePreviewBanner } from '@/components/common/MaintenancePreviewBanner';

function setCookie(value: string | null) {
  document.cookie = value
    ? `inx_maintenance_preview=${value}; path=/`
    : 'inx_maintenance_preview=; path=/; max-age=0';
}

describe('MaintenancePreviewBanner', () => {
  afterEach(() => {
    cleanup();
    setCookie(null);
    pathname = '/jobs';
    vi.unstubAllGlobals();
  });

  // Let the component finish handling a fetch response (json + state update).
  const settle = async () => {
    for (let i = 0; i < 5; i++) await act(async () => {});
  };

  const statusFetch = (body: unknown, status = 200) =>
    vi.fn(() =>
      Promise.resolve(
        new Response(JSON.stringify(body), {
          status,
          headers: { 'Content-Type': 'application/json' },
        })
      )
    );

  it('shows when the proxy marked an admin preview', () => {
    vi.stubGlobal('fetch', statusFetch({ enabled: true }));
    setCookie('1');
    render(<MaintenancePreviewBanner />);
    expect(screen.getByText(/Only admins can see the site/)).toBeDefined();
  });

  it('stays hidden without the cookie', () => {
    render(<MaintenancePreviewBanner />);
    expect(screen.queryByText(/Only admins can see the site/)).toBeNull();
  });

  it('stays hidden inside the admin panel and does not poll there', () => {
    const fetchMock = statusFetch({ enabled: true });
    vi.stubGlobal('fetch', fetchMock);
    setCookie('1');
    pathname = '/admin/jobs';
    render(<MaintenancePreviewBanner />);
    expect(screen.queryByText(/Only admins can see the site/)).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('hides itself and clears the cookie once maintenance is off', async () => {
    const fetchMock = statusFetch({ enabled: false, message: null });
    vi.stubGlobal('fetch', fetchMock);
    setCookie('1');
    render(<MaintenancePreviewBanner />);

    await waitFor(() => expect(screen.queryByText(/Only admins can see the site/)).toBeNull());
    expect(fetchMock).toHaveBeenCalledWith('/api/maintenance', { cache: 'no-store' });
    expect(document.cookie).not.toContain('inx_maintenance_preview=1');
  });

  it('keeps showing while maintenance is still on', async () => {
    const fetchMock = statusFetch({ enabled: true, message: null });
    vi.stubGlobal('fetch', fetchMock);
    setCookie('1');
    render(<MaintenancePreviewBanner />);

    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    await settle();
    expect(screen.getByText(/Only admins can see the site/)).toBeDefined();
    expect(document.cookie).toContain('inx_maintenance_preview=1');
  });

  it.each([
    ['a 5xx', () => statusFetch({ detail: 'boom' }, 503)],
    ['a network error', () => vi.fn(() => Promise.reject(new Error('offline')))],
  ])('keeps showing when the check fails with %s', async (_label, makeFetch) => {
    const fetchMock = makeFetch();
    vi.stubGlobal('fetch', fetchMock);
    setCookie('1');
    render(<MaintenancePreviewBanner />);

    await waitFor(() => expect(fetchMock).toHaveBeenCalled());
    await settle();
    expect(screen.getByText(/Only admins can see the site/)).toBeDefined();
    expect(document.cookie).toContain('inx_maintenance_preview=1');
  });

  it('re-checks every 30 s and when the tab becomes visible, and stops on unmount', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] });
    try {
      const fetchMock = statusFetch({ enabled: true });
      vi.stubGlobal('fetch', fetchMock);
      setCookie('1');
      const { unmount } = render(<MaintenancePreviewBanner />);
      await settle();
      expect(fetchMock).toHaveBeenCalledTimes(1);

      await act(async () => {
        vi.advanceTimersByTime(30_000);
      });
      expect(fetchMock).toHaveBeenCalledTimes(2);

      await act(async () => {
        document.dispatchEvent(new Event('visibilitychange'));
      });
      expect(fetchMock).toHaveBeenCalledTimes(3);

      unmount();
      await act(async () => {
        vi.advanceTimersByTime(60_000);
        document.dispatchEvent(new Event('visibilitychange'));
      });
      expect(fetchMock).toHaveBeenCalledTimes(3);
    } finally {
      vi.useRealTimers();
    }
  });

  it('skips checks while the tab is hidden', async () => {
    const fetchMock = statusFetch({ enabled: false });
    vi.stubGlobal('fetch', fetchMock);
    const visibility = vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');
    try {
      setCookie('1');
      render(<MaintenancePreviewBanner />);
      await settle();
      expect(fetchMock).not.toHaveBeenCalled();
      expect(screen.getByText(/Only admins can see the site/)).toBeDefined();
    } finally {
      visibility.mockRestore();
    }
  });
});
