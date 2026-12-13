import { redirect } from 'next/navigation';
import type { Metadata } from 'next';
import { auth } from '@/auth';
import { verifyAdminAccess } from '@/lib/admin-access.server';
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

  const access = await verifyAdminAccess();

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
    >
      {children}
    </AdminLayoutClient>
  );
}
