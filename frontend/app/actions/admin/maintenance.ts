'use server';

import { MaintenanceStatusSchema } from '@/lib/schemas';
import { fetchAdminEndpoint } from '@/lib/admin-api';
import { resetMaintenanceCache } from '@/lib/maintenance.server';
import type { AdminMaintenanceStatus } from './types';

export async function setMaintenanceMode(
  enabled: boolean,
  message: string | null
): Promise<{ data?: AdminMaintenanceStatus; error?: string }> {
  const result = await fetchAdminEndpoint<AdminMaintenanceStatus>(
    '/admin/maintenance',
    {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled, message }),
      cache: 'no-store',
    },
    MaintenanceStatusSchema,
    'Failed to update maintenance mode'
  );
  if (result.data) resetMaintenanceCache();
  return result;
}
