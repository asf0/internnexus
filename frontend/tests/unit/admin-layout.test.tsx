import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('next/navigation', () => ({
  redirect: vi.fn(() => {
    throw new Error('NEXT_REDIRECT');
  }),
}));
vi.mock('@/auth', () => ({ auth: vi.fn() }));
vi.mock('@/lib/admin-access.server', () => ({ verifyAdminAccess: vi.fn() }));
vi.mock('@/lib/admin-api', () => ({ fetchAdminData: vi.fn() }));

import { redirect } from 'next/navigation';
import { auth } from '@/auth';
import { verifyAdminAccess } from '@/lib/admin-access.server';
import { fetchAdminData } from '@/lib/admin-api';
import AdminLayout from '@/app/admin/layout';

const session = { user: { id: 'u1', name: 'Admin', email: 'a@example.test', image: null } };

async function renderLayout() {
  return AdminLayout({ children: null });
}

describe('AdminLayout', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    // auth() is overloaded (middleware wrapper too); the layout only awaits a session.
    (vi.mocked(auth) as unknown as { mockResolvedValue: (v: unknown) => void }).mockResolvedValue(
      session
    );
    vi.mocked(fetchAdminData).mockResolvedValue({ enabled: true, message: null });
  });

  it('starts the access check and the maintenance read together', async () => {
    let releaseAccess: (value: 'admin') => void = () => {};
    vi.mocked(verifyAdminAccess).mockReturnValue(
      new Promise((resolve) => {
        releaseAccess = resolve;
      })
    );
    const pending = renderLayout();
    await vi.waitFor(() =>
      expect(fetchAdminData).toHaveBeenCalledWith('/admin/maintenance', expect.anything())
    );
    releaseAccess('admin');
    const element = await pending;
    expect(element.props).toMatchObject({ isAdmin: true, maintenanceEnabled: true });
  });

  it.each(['denied', 'error'] as const)(
    'ignores the maintenance flag when access is %s',
    async (access) => {
      vi.mocked(verifyAdminAccess).mockResolvedValue(access);
      const element = await renderLayout();
      expect(element.props).toMatchObject({
        isAdmin: false,
        loadFailed: access === 'error',
        maintenanceEnabled: false,
      });
    }
  );

  it('redirects signed-out visitors before calling the backend', async () => {
    (vi.mocked(auth) as unknown as { mockResolvedValue: (v: unknown) => void }).mockResolvedValue(
      null
    );
    await expect(renderLayout()).rejects.toThrow('NEXT_REDIRECT');
    expect(redirect).toHaveBeenCalled();
    expect(verifyAdminAccess).not.toHaveBeenCalled();
    expect(fetchAdminData).not.toHaveBeenCalled();
  });
});
