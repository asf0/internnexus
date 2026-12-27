import { getBackendToken } from '@/lib/auth.server';
import {
  AdminDailyActivitySchema,
  AdminOverviewSchema,
  ClickStatsSchema,
  JobStatsSchema,
} from '@/lib/schemas';
import { AdminTokenUnavailable } from '@/components/admin/ui';
import { fetchAdminData } from '@/lib/admin-api';
import AdminDashboardClient from './AdminDashboardClient';

export default async function AdminDashboardPage() {
  const tokenResult = await getBackendToken();
  if (!tokenResult.ok) return <AdminTokenUnavailable />;

  const [overview, daily, jobStats, clickStats] = await Promise.all([
    fetchAdminData('/admin/overview', AdminOverviewSchema),
    fetchAdminData('/admin/overview/daily?days=30', AdminDailyActivitySchema),
    fetchAdminData('/admin/jobs/stats', JobStatsSchema),
    fetchAdminData('/admin/clicks/stats', ClickStatsSchema),
  ]);

  if (!overview) {
    return (
      <div
        role="alert"
        className="border-border text-foreground-secondary rounded border p-4 text-sm"
      >
        The dashboard could not load system data. Reload the page; if it keeps failing, check that
        the backend is up.
      </div>
    );
  }

  return (
    <AdminDashboardClient
      overview={overview}
      daily={daily}
      jobsByCategory={jobStats?.jobs_by_category ?? null}
      topJobs={clickStats?.top_jobs ?? null}
    />
  );
}
