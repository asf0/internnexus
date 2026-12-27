import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, cleanup, fireEvent, within } from '@testing-library/react';

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => '/admin/jobs/123',
}));

vi.mock('@/app/actions/auth', () => ({
  logoutUser: vi.fn(() => Promise.resolve({ success: true })),
}));

import AdminLayoutClient, { getBreadcrumbs, getSelectedKey } from '@/app/admin/AdminLayoutClient';

afterEach(() => {
  cleanup();
});

describe('AdminLayoutClient', () => {
  it('renders fixed admin navigation and content for admins', () => {
    render(
      <AdminLayoutClient
        user={{ id: 'user-1', name: 'Ada Admin', email: 'ada@example.com', image: null }}
        isAdmin={true}
      >
        <main>Admin body</main>
      </AdminLayoutClient>
    );

    // One sidebar; the mobile drawer only mounts when opened.
    const navs = screen.getAllByLabelText('Admin navigation');
    expect(navs).toHaveLength(1);
    const sidebar = within(navs[0]);
    for (const label of ['Jobs', 'Boards', 'MCP keys', 'MCP usage', 'Audit log', 'Pipeline']) {
      expect(sidebar.getByRole('link', { name: label })).toBeDefined();
    }
    // /admin/jobs/123 selects Jobs and shows a breadcrumb back to the list.
    expect(sidebar.getByRole('link', { name: 'Jobs' }).getAttribute('aria-current')).toBe('page');
    const crumbs = screen.getByRole('navigation', { name: 'Breadcrumb' });
    expect(crumbs.textContent).toContain('Details');
    expect(screen.getByText('Admin body')).toBeDefined();
    expect(screen.queryByLabelText('Collapse sidebar')).toBeNull();
  });

  it('shows the maintenance banner and menu entry when maintenance is on', () => {
    render(
      <AdminLayoutClient
        user={{ id: 'user-1', name: 'Ada Admin', email: 'ada@example.com', image: null }}
        isAdmin={true}
        maintenanceEnabled={true}
      >
        <main>Admin body</main>
      </AdminLayoutClient>
    );

    expect(screen.getByText('Maintenance mode is on.')).toBeDefined();
    expect(screen.getAllByText('Maintenance').length).toBeGreaterThan(0);
  });

  it('hides the maintenance banner when maintenance is off', () => {
    render(
      <AdminLayoutClient user={{ id: 'user-1', email: 'ada@example.com' }} isAdmin={true}>
        <main>Admin body</main>
      </AdminLayoutClient>
    );

    expect(screen.queryByText('Maintenance mode is on.')).toBeNull();
  });

  it('renders access denied for non-admin users', () => {
    render(
      <AdminLayoutClient user={{ id: 'user-1', email: 'user@example.com' }} isAdmin={false}>
        <main>Admin body</main>
      </AdminLayoutClient>
    );

    expect(screen.getByText('Access Denied')).toBeDefined();
    expect(screen.queryByText('Admin body')).toBeNull();
  });

  it('shows a retry state instead of access denied when the admin check failed', () => {
    render(
      <AdminLayoutClient
        user={{ id: 'user-1', email: 'user@example.com' }}
        isAdmin={false}
        loadFailed
      >
        <main>Admin body</main>
      </AdminLayoutClient>
    );

    expect(screen.getByText('Unable to verify access')).toBeDefined();
    expect(screen.getByText('Retry')).toBeDefined();
    expect(screen.queryByText('Access Denied')).toBeNull();
  });

  it('opens and closes the mobile navigation drawer and exposes a single View site link per layout', () => {
    render(
      <AdminLayoutClient user={{ id: 'user-1', email: 'ada@example.com' }} isAdmin={true}>
        <main>Admin body</main>
      </AdminLayoutClient>
    );

    // Desktop has exactly one "View site" link (in the sidebar, not duplicated in the header).
    expect(screen.getAllByRole('link', { name: 'View site' })).toHaveLength(1);

    fireEvent.click(screen.getByRole('button', { name: 'Open navigation' }));
    const drawer = screen.getByRole('dialog', { name: 'Admin navigation menu' });
    expect(within(drawer).getByRole('link', { name: 'Boards' })).toBeDefined();
    expect(within(drawer).getByRole('link', { name: 'View site' })).toHaveAttribute('href', '/');
    expect(screen.getAllByLabelText('Admin navigation')).toHaveLength(2);

    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('dialog', { name: 'Admin navigation menu' })).toBeNull();
  });
});

describe('admin route helpers', () => {
  it('selects the section by longest prefix, not the dashboard', () => {
    expect(getSelectedKey('/admin')).toBe('/admin');
    expect(getSelectedKey('/admin/jobs')).toBe('/admin/jobs');
    expect(getSelectedKey('/admin/jobs/abc')).toBe('/admin/jobs');
    expect(getSelectedKey('/admin/mcp-keys')).toBe('/admin/mcp-keys');
    // A shared prefix is not a match: /admin/jobsx is not the jobs section.
    expect(getSelectedKey('/admin/jobsx')).toBe('/admin');
  });

  it('builds breadcrumbs for list and detail pages', () => {
    expect(getBreadcrumbs('/admin')).toEqual([{ label: 'Dashboard' }]);
    expect(getBreadcrumbs('/admin/audit-log')).toEqual([{ label: 'Audit log' }]);
    expect(getBreadcrumbs('/admin/users/u1')).toEqual([
      { label: 'Users', href: '/admin/users' },
      { label: 'Details' },
    ]);
  });
});
