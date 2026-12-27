import type { AdminColumn } from '@/components/admin/ui';
import { formatDateTime, addUtmParams } from './utils';
import type { ClickStats, JobClick, ClicksByUser } from './types';

export function createTopJobsColumns(): AdminColumn<ClickStats['top_jobs'][number]>[] {
  return [
    {
      title: 'Job Title',
      dataIndex: 'title',
      key: 'title',
      ellipsis: true,
      priority: 'primary',
    },
    {
      title: 'Company',
      dataIndex: 'company',
      key: 'company',
      ellipsis: true,
      priority: 'secondary',
    },
    {
      title: 'Clicks',
      dataIndex: 'click_count',
      key: 'click_count',
      priority: 'secondary',
      render: (count: number) => (
        <span className="text-accent font-semibold">{count.toLocaleString('en-US')}</span>
      ),
    },
  ];
}

export function createTrafficColumns(): AdminColumn<{ value: string; click_count: number }>[] {
  return [
    {
      title: 'Value',
      dataIndex: 'value',
      key: 'value',
      ellipsis: true,
      priority: 'primary',
      render: (value: string) => <span className="text-foreground">{value || 'unknown'}</span>,
    },
    {
      title: 'Clicks',
      dataIndex: 'click_count',
      key: 'click_count',
      width: 120,
      priority: 'secondary',
      render: (count: number) => (
        <span className="text-accent font-semibold">{count.toLocaleString('en-US')}</span>
      ),
    },
  ];
}

export function createRecentClicksColumns(): AdminColumn<JobClick>[] {
  return [
    {
      title: 'Job Title',
      dataIndex: 'job_title',
      key: 'job_title',
      ellipsis: true,
      priority: 'primary',
      render: (_title: string, record: JobClick) => {
        const href = record.apply_url ? addUtmParams(record.apply_url) : null;
        if (href) {
          return (
            <a
              href={href}
              target="_blank"
              rel="noopener noreferrer"
              className="text-accent hover:text-accent-hover hover:underline"
            >
              {record.job_title}
            </a>
          );
        }
        return <span className="text-foreground">{record.job_title}</span>;
      },
    },
    {
      title: 'Company',
      dataIndex: 'company',
      key: 'company',
      ellipsis: true,
      priority: 'secondary',
      render: (company: string) => <span className="text-foreground-muted">{company}</span>,
    },
    {
      title: 'Clicked At',
      dataIndex: 'clicked_at',
      key: 'clicked_at',
      width: 160,
      priority: 'secondary',
      render: (date: string) => (
        <span className="text-foreground-muted text-sm">{formatDateTime(date)}</span>
      ),
    },
    {
      title: 'User',
      dataIndex: 'user_id',
      key: 'user_id',
      width: 180,
      priority: 'detail',
      render: (_: unknown, record: JobClick) => (
        <span className="text-foreground-muted text-sm">{record.user_email || 'Anonymous'}</span>
      ),
    },
  ];
}

export function createTopUsersColumns(): AdminColumn<ClicksByUser>[] {
  return [
    {
      title: 'User Email',
      dataIndex: 'email',
      key: 'email',
      ellipsis: true,
      priority: 'primary',
      render: (email: string | null) => (
        <span className="text-foreground">{email || 'Anonymous'}</span>
      ),
    },
    {
      title: 'Name',
      dataIndex: 'name',
      key: 'name',
      ellipsis: true,
      priority: 'secondary',
      render: (name: string | null) => (
        <span className="text-foreground-muted">{name || 'Anonymous'}</span>
      ),
    },
    {
      title: 'Click Count',
      dataIndex: 'click_count',
      key: 'click_count',
      width: 120,
      priority: 'secondary',
      render: (count: number) => (
        <span className="text-accent font-semibold">{count.toLocaleString('en-US')}</span>
      ),
    },
  ];
}
