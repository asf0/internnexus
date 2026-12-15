import { redirect } from 'next/navigation';
import type { Metadata } from 'next';
import { auth } from '@/auth';
import { verifyAdminAccess } from '@/lib/admin-access.server';
import { fetchAdminData } from '@/lib/admin-api';
import { MaintenanceStatusSchema } from '@/lib/schemas';
import AdminLayoutClient from './AdminLayoutClient';

// Defense in depth alongside the robots.txt disallow: authenticated admin
// pages should never be indexed even if a crawler reaches one.
export const metadata: Metadata = {
  robots: { index: false, follow: false },
};

export default async function AdminLayout({ children }: { readonly children: React.ReactNode }) {
  const session = await auth();

  if (!session?.user) {
    redirect('/?auth=required&callbackUrl=/admin');
  }

  // Both run at once: for a non-admin the maintenance read just fails (403)
  // and is ignored. Read straight from the admin API (uncached) so the banner
  // flips as soon as the toggle's router.refresh() re-renders this layout.
  const [access, maintenanceStatus] = await Promise.all([
    verifyAdminAccess(),
    fetchAdminData('/admin/maintenance', MaintenanceStatusSchema),
  ]);
  const maintenance = access === 'admin' ? maintenanceStatus : null;

  return (
    <AdminLayoutClient
      user={{
        id: session.user.id,
        name: session.user.name,
        email: session.user.email,
        image: session.user.image,
      }}
      isAdmin={access === 'admin'}
      loadFailed={access === 'error'}
      maintenanceEnabled={maintenance?.enabled ?? false}
    >
      {children}
    </AdminLayoutClient>
  );
}
