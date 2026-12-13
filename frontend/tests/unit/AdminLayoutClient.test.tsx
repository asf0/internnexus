import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';

vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => '/admin/jobs/123',
}));

vi.mock('@/app/actions/auth', () => ({
  logoutUser: vi.fn(() => Promise.resolve({ success: true })),
}));

import AdminLayoutClient from '@/app/admin/AdminLayoutClient';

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

    const navs = screen.getAllByLabelText('Admin navigation');
    expect(navs).toHaveLength(2);
    expect(screen.getAllByText('Jobs').length).toBeGreaterThan(0);
    expect(screen.getAllByText('MCP usage').length).toBeGreaterThan(0);
    expect(screen.getByText('InternNexus Admin')).toBeDefined();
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
});
