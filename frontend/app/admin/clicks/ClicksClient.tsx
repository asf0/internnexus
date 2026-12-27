'use client';

import { useState } from 'react';
import { DailyBarChart } from '@/components/admin/charts/DailyBarChart';
import DayDetailModal from '@/components/admin/DayDetailModal';
import { Alert, LoadingSpinner, PageHeader } from '@/components/ui';
import { AdminCard, AdminTable } from '@/components/admin/ui';
import { useClicksByUser } from './useClicksByUser';
import { ClickStatsCards } from './ClickStatsCards';
import {
  createTopJobsColumns,
  createTrafficColumns,
  createRecentClicksColumns,
  createTopUsersColumns,
} from './columns';
import type { ClickStats, ClickByDay, ClicksListResponse } from './types';

interface ClicksClientProps {
  readonly clickStats: ClickStats;
  readonly clicksByDay: Array<ClickByDay> | null;
  readonly recentClicks: ClicksListResponse | null;
}

export function ClicksClient({ clickStats, clicksByDay, recentClicks }: ClicksClientProps) {
  const {
    clicksByUser,
    loading: clicksByUserLoading,
    error: clicksByUserError,
  } = useClicksByUser(20);
  const [selectedDate, setSelectedDate] = useState<string | null>(null);
  const [isDayModalOpen, setIsDayModalOpen] = useState(false);

  const openDayModal = (date: string) => {
    setSelectedDate(date);
    setIsDayModalOpen(true);
  };

  const closeDayModal = () => {
    setIsDayModalOpen(false);
    setSelectedDate(null);
  };

  const topJobsColumns = createTopJobsColumns();
  const trafficColumns = createTrafficColumns();
  const recentClicksColumns = createRecentClicksColumns();
  const topUsersColumns = createTopUsersColumns();

  return (
    <div className="space-y-6">
      <PageHeader
        title="Clicks"
        description="Who clicks through to apply, for which jobs, and from where."
      />

      <ClickStatsCards clickStats={clickStats} />

      <AdminCard
        title="Clicks by day"
        description="Last 30 days, by UTC day. Select a bar to see that day in detail."
      >
        {clicksByDay && clicksByDay.length > 0 ? (
          <DailyBarChart
            data={clicksByDay.map((day) => ({ date: day.date, value: day.clicks }))}
            valueLabel="Clicks"
            height={220}
            onSelectDate={openDayModal}
          />
        ) : (
          <p className="text-foreground-muted py-6 text-center text-sm">
            {clicksByDay ? 'No clicks in the last 30 days.' : 'Daily clicks could not be loaded.'}
          </p>
        )}
        {clicksByDay && clicksByDay.length > 0 && (
          <div className="mt-3 flex flex-wrap gap-1.5">
            <span className="text-foreground-muted mr-1 text-xs leading-6">Open a day:</span>
            {clicksByDay
              .filter((day) => day.clicks > 0)
              .slice(-7)
              .map((day) => (
                <button
                  key={day.date}
                  type="button"
                  onClick={() => openDayModal(day.date)}
                  className="border-border text-foreground-secondary hover:bg-surface-subtle rounded border px-2 text-xs leading-6"
                >
                  {day.date.slice(5)}
                </button>
              ))}
          </div>
        )}
      </AdminCard>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <AdminCard title="Top jobs by clicks" flush>
          <AdminTable
            bordered={false}
            dataSource={clickStats.top_jobs}
            columns={topJobsColumns}
            rowKey="job_id"
            pagination={false}
            size="small"
            emptyText="No clicks recorded yet"
          />
        </AdminCard>

        <AdminCard title="Recent clicks" flush>
          {recentClicks ? (
            <>
              <AdminTable
                bordered={false}
                dataSource={recentClicks.items}
                columns={recentClicksColumns}
                rowKey="id"
                pagination={false}
                size="small"
                emptyText="No recent clicks"
              />
              {recentClicks.total > 50 && (
                <div className="border-border border-t px-5 py-3 text-center">
                  <span className="text-foreground-muted text-sm">
                    Showing 50 of {recentClicks.total.toLocaleString('en-US')} total clicks
                  </span>
                </div>
              )}
            </>
          ) : (
            <p role="alert" className="text-danger-text px-5 py-4 text-sm">
              Recent clicks could not be loaded.
            </p>
          )}
        </AdminCard>
      </div>

      <AdminCard title="Top users by clicks" flush>
        {clicksByUserError && (
          <Alert type="error" className="m-5">
            {clicksByUserError}
          </Alert>
        )}
        {clicksByUserLoading ? (
          <div className="flex justify-center py-8">
            <LoadingSpinner />
          </div>
        ) : (
          <AdminTable
            bordered={false}
            dataSource={clicksByUser}
            columns={topUsersColumns}
            rowKey={(record) => record.user_id || 'anonymous'}
            pagination={false}
            size="small"
            emptyText="No user click data available"
          />
        )}
      </AdminCard>

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
        <AdminCard title="Top sources" flush>
          <AdminTable
            bordered={false}
            dataSource={clickStats.top_sources || []}
            columns={trafficColumns}
            rowKey={(record) => `source-${record.value}`}
            pagination={false}
            size="small"
          />
        </AdminCard>
        <AdminCard title="Top mediums" flush>
          <AdminTable
            bordered={false}
            dataSource={clickStats.top_mediums || []}
            columns={trafficColumns}
            rowKey={(record) => `medium-${record.value}`}
            pagination={false}
            size="small"
          />
        </AdminCard>
        <AdminCard title="Top campaigns" flush>
          <AdminTable
            bordered={false}
            dataSource={clickStats.top_campaigns || []}
            columns={trafficColumns}
            rowKey={(record) => `campaign-${record.value}`}
            pagination={false}
            size="small"
          />
        </AdminCard>
      </div>

      <DayDetailModal isOpen={isDayModalOpen} onClose={closeDayModal} date={selectedDate} />
    </div>
  );
}
