import { z } from 'zod';
import { AdminTokenUnavailable } from '@/components/admin/ui';
import { getBackendToken } from '@/lib/auth.server';
import {
  ClickByDayArraySchema,
  ClicksByUserSchema,
  ClickStatsSchema,
  ClicksListResponseSchema,
} from '@/lib/schemas';
import { fetchAdminData } from '@/lib/admin-api';
import { ClicksClient } from './ClicksClient';

export default async function AdminClicksPage() {
  const tokenResult = await getBackendToken();
  if (!tokenResult.ok) return <AdminTokenUnavailable />;

  // Fetch all data in parallel
  const [clickStats, clicksByDay, recentClicks, clicksByUser] = await Promise.all([
    fetchAdminData('/admin/clicks/stats', ClickStatsSchema),
    fetchAdminData('/admin/clicks/by-day?days=30', ClickByDayArraySchema),
    fetchAdminData('/admin/clicks?page=1&page_size=50', ClicksListResponseSchema),
    fetchAdminData('/admin/clicks/by-user?limit=20', z.array(ClicksByUserSchema)),
  ]);

  if (!clickStats) {
    return (
      <div className="border-border text-foreground-secondary rounded border p-4 text-sm">
        Failed to load click analytics.
      </div>
    );
  }

  return (
    <ClicksClient
      clickStats={clickStats}
      clicksByDay={clicksByDay}
      recentClicks={recentClicks}
      clicksByUser={clicksByUser}
    />
  );
}
