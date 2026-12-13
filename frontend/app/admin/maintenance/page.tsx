import { fetchAdminData } from '@/lib/admin-api';
import { MaintenanceStatusSchema } from '@/lib/schemas';
import type { AdminMaintenanceStatus } from '@/app/actions/admin';
import MaintenanceClient from './MaintenanceClient';

export const dynamic = 'force-dynamic';

export default async function MaintenancePage() {
  const status = await fetchAdminData<AdminMaintenanceStatus>(
    '/admin/maintenance',
    MaintenanceStatusSchema
  );

  if (!status) {
    return (
      <div className="border-border text-foreground-secondary rounded border p-4 text-sm">
        Failed to load maintenance status.
      </div>
    );
  }

  return <MaintenanceClient initialStatus={status} />;
}
