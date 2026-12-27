import { fetchUser } from '@/app/actions/admin';
import { getCurrentAdmin } from '@/lib/admin-access.server';
import { isUuid } from '@/lib/admin-utils';
import UserDetailClient from './UserDetailClient';

export default async function AdminUserDetailPage({
  params,
}: {
  readonly params: Promise<{ id: string }>;
}) {
  const { id } = await params;
  // Only a UUID reaches the backend path; anything else is simply not found.
  const [user, currentAdmin] = await Promise.all([
    isUuid(id) ? fetchUser(id) : null,
    getCurrentAdmin(),
  ]);
  const loadError = user && !user.data && user.status !== 404 ? user.error : undefined;
  return (
    <UserDetailClient
      userId={id}
      initialUser={user?.data ?? null}
      currentAdmin={currentAdmin}
      loadError={loadError}
    />
  );
}
