import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';

const push = vi.fn();
const replace = vi.fn();
const refresh = vi.fn();
// Stable, like Next's own router instance.
const router = { push, replace, refresh };
vi.mock('next/navigation', () => ({
  useRouter: () => router,
  usePathname: () => '/admin/jobs',
}));

// No app router in unit tests, so next/link would never reach onNavigate.
// A plain anchor that calls it on click is enough to test the wiring.
vi.mock('next/link', () => ({
  default: ({
    href,
    onNavigate,
    children,
    scroll: _scroll,
    prefetch: _prefetch,
    ...rest
  }: {
    href: string;
    onNavigate?: (event: { preventDefault: () => void }) => void;
    children: React.ReactNode;
    scroll?: boolean;
    prefetch?: boolean;
  }) => (
    <a
      href={href}
      {...rest}
      onClick={(event) => {
        event.preventDefault();
        onNavigate?.({ preventDefault: () => {} });
      }}
    >
      {children}
    </a>
  ),
}));

import { AdminNavigationProvider, AdminTable, useAdminNavigation } from '@/components/admin/ui';

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

function Probe() {
  const navigation = useAdminNavigation();
  return (
    <>
      <button onClick={() => navigation?.navigate('/admin/jobs?search=a', { replace: true })}>
        replace
      </button>
      <button onClick={() => navigation?.navigate('/admin/jobs?page=2')}>push</button>
      <button onClick={() => navigation?.refresh()}>refresh</button>
    </>
  );
}

describe('AdminNavigationProvider', () => {
  it('routes navigate and refresh through the router without scrolling by default', () => {
    render(
      <AdminNavigationProvider>
        <Probe />
      </AdminNavigationProvider>
    );
    fireEvent.click(screen.getByText('replace'));
    fireEvent.click(screen.getByText('push'));
    fireEvent.click(screen.getByText('refresh'));
    expect(replace).toHaveBeenCalledWith('/admin/jobs?search=a', { scroll: false });
    expect(push).toHaveBeenCalledWith('/admin/jobs?page=2', { scroll: false });
    expect(refresh).toHaveBeenCalledTimes(1);
  });

  it('keeps navigate and refresh stable while a navigation is pending', async () => {
    const seen = new Set<unknown>();
    let lastPending = false;
    const pendingStates: boolean[] = [];
    function Recorder() {
      const navigation = useAdminNavigation();
      seen.add(navigation?.navigate);
      seen.add(navigation?.refresh);
      if (navigation && navigation.pending !== lastPending) {
        lastPending = navigation.pending;
        pendingStates.push(navigation.pending);
      }
      return <button onClick={() => navigation?.navigate('/admin/jobs?search=x')}>go</button>;
    }
    render(
      <AdminNavigationProvider>
        <Recorder />
      </AdminNavigationProvider>
    );
    await act(async () => {
      fireEvent.click(screen.getByText('go'));
    });
    // pending really flipped (so renders happened in both states)...
    expect(pendingStates).toEqual([true, false]);
    // ...and there was one navigate and one refresh function throughout.
    expect(seen.size).toBe(2);
    expect(push).toHaveBeenCalledTimes(1);
  });

  it('is absent outside the admin shell', () => {
    let seen: unknown = 'unset';
    function Reader() {
      seen = useAdminNavigation();
      return null;
    }
    render(<Reader />);
    expect(seen).toBeNull();
  });
});

describe('AdminTable inside the admin shell', () => {
  const rows = Array.from({ length: 3 }, (_, i) => ({ id: `r${i}`, name: `Row ${i}` }));
  const table = (
    <AdminNavigationProvider>
      <AdminTable
        dataSource={rows}
        rowKey="id"
        columns={[{ title: 'Name', dataIndex: 'name', key: 'name', sortKey: 'name' }]}
        sort={{
          by: 'created_at',
          order: 'desc',
          buildSortUrl: (by, o) => `/t?sort_by=${by}&o=${o}`,
        }}
        pagination={{ current: 1, pageSize: 1, total: 3, buildPageUrl: (p) => `/t?page=${p}` }}
      />
    </AdminNavigationProvider>
  );

  it('sends sort and page link clicks through the tracked navigation', async () => {
    render(table);
    await act(async () => {
      fireEvent.click(screen.getAllByRole('link', { name: /name/i })[0]);
    });
    expect(push).toHaveBeenCalledWith('/t?sort_by=name&o=desc', { scroll: false });

    await act(async () => {
      fireEvent.click(screen.getByRole('link', { name: 'Go to page 2' }));
    });
    // Page changes scroll back up, as a plain link would.
    expect(push).toHaveBeenCalledWith('/t?page=2', { scroll: true });
  });
});
