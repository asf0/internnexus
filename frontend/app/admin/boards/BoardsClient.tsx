'use client';

import Link from 'next/link';
import { PageHeader } from '@/components/ui';
import {
  AdminCard,
  AdminTable,
  AdminTag,
  AdminTime,
  FilterForm,
  FilterSelect,
  FilterText,
  type AdminColumn,
  type AdminSortOrder,
} from '@/components/admin/ui';
import type {
  AdminBoard,
  BoardSourceStats,
  BoardStats,
  PaginatedResponse,
} from '@/app/actions/admin';
import {
  RETIRE_AFTER_DAYS,
  UNVERIFIED_OPTIONS,
  WARN_AFTER_DAYS,
  type BoardsFilters,
} from './constants';

interface BoardsClientProps {
  readonly stats: BoardStats | null;
  readonly boards: PaginatedResponse<AdminBoard> | null;
  readonly filters: BoardsFilters;
  readonly pageSize: number;
}

function boardsUrl(filters: BoardsFilters, changes: Partial<BoardsFilters>): string {
  const next = { ...filters, ...changes };
  const params = new URLSearchParams();
  if (next.search) params.set('search', next.search);
  if (next.source) params.set('source', next.source);
  if (next.minDays) params.set('min_days', next.minDays);
  if (next.sortBy !== 'last_verified_at') params.set('sort_by', next.sortBy);
  if (next.sortOrder !== 'asc') params.set('sort_order', next.sortOrder);
  if (next.page > 1) params.set('page', String(next.page));
  const query = params.toString();
  return query ? `/admin/boards?${query}` : '/admin/boards';
}

function AgeTag({ days }: { readonly days: number }) {
  const whole = Math.floor(days);
  const text = whole < 1 ? 'Today' : `${whole} ${whole === 1 ? 'day' : 'days'}`;
  if (days >= RETIRE_AFTER_DAYS) return <AdminTag color="error">{text}</AdminTag>;
  if (days >= WARN_AFTER_DAYS) return <AdminTag color="warning">{text}</AdminTag>;
  return <span className="text-foreground-secondary text-sm">{text}</span>;
}

function CountCell({ value, tone }: { readonly value: number; readonly tone?: 'warn' | 'bad' }) {
  if (value === 0) return <span className="text-foreground-muted tabular-nums">0</span>;
  const color =
    tone === 'bad'
      ? 'text-danger-text font-semibold'
      : tone === 'warn'
        ? 'text-warning font-semibold'
        : '';
  return <span className={`tabular-nums ${color}`}>{value.toLocaleString('en-US')}</span>;
}

export default function BoardsClient({ stats, boards, filters, pageSize }: BoardsClientProps) {
  const sourceColumns: AdminColumn<BoardSourceStats>[] = [
    {
      title: 'Source',
      dataIndex: 'source',
      key: 'source',
      priority: 'primary',
      render: (source: string) => (
        <Link
          href={boardsUrl(filters, { source, page: 1 })}
          className="text-accent-text font-medium hover:underline"
        >
          {source}
        </Link>
      ),
    },
    {
      title: 'Boards',
      dataIndex: 'boards',
      key: 'boards',
      align: 'right',
      priority: 'secondary',
      render: (value: number) => <CountCell value={value} />,
    },
    {
      title: 'Jobs listed',
      dataIndex: 'jobs_listed',
      key: 'jobs_listed',
      align: 'right',
      priority: 'detail',
      render: (value: number) => <CountCell value={value} />,
    },
    {
      title: 'Active jobs',
      dataIndex: 'active_jobs',
      key: 'active_jobs',
      align: 'right',
      priority: 'secondary',
      render: (value: number) => <CountCell value={value} />,
    },
    {
      title: `Unverified ${WARN_AFTER_DAYS}+ days`,
      dataIndex: 'unverified_11d',
      key: 'unverified_11d',
      align: 'right',
      priority: 'secondary',
      render: (value: number) => <CountCell value={value} tone="warn" />,
    },
    {
      title: `${RETIRE_AFTER_DAYS}+ days`,
      dataIndex: 'unverified_14d',
      key: 'unverified_14d',
      align: 'right',
      priority: 'detail',
      mobileLabel: `Unverified ${RETIRE_AFTER_DAYS}+ days`,
      render: (value: number) => <CountCell value={value} tone="bad" />,
    },
    {
      title: 'Last verified',
      dataIndex: 'last_verified_at',
      key: 'last_verified_at',
      priority: 'detail',
      render: (value: string | null) => <AdminTime value={value} mode="relative" />,
    },
  ];

  const boardColumns: AdminColumn<AdminBoard>[] = [
    {
      title: 'Company board',
      dataIndex: 'company_slug',
      key: 'company_slug',
      sortKey: 'company_slug',
      priority: 'primary',
      ellipsis: true,
      render: (slug: string) => <span className="text-foreground font-medium">{slug}</span>,
    },
    {
      title: 'Source',
      dataIndex: 'source',
      key: 'source',
      width: 150,
      priority: 'secondary',
      render: (source: string) => <AdminTag>{source}</AdminTag>,
    },
    {
      title: 'Jobs listed',
      dataIndex: 'job_count',
      key: 'job_count',
      sortKey: 'job_count',
      width: 130,
      align: 'right',
      priority: 'secondary',
      render: (value: number) => <CountCell value={value} />,
    },
    {
      title: 'Unverified for',
      dataIndex: 'days_since_verified',
      key: 'days_since_verified',
      sortKey: 'last_verified_at',
      width: 160,
      priority: 'secondary',
      render: (days: number) => <AgeTag days={days} />,
    },
    {
      title: 'Last verified',
      dataIndex: 'last_verified_at',
      key: 'last_verified_at',
      width: 220,
      priority: 'detail',
      render: (value: string) => <AdminTime value={value} />,
    },
    {
      title: 'Listing last changed',
      dataIndex: 'changed_at',
      key: 'changed_at',
      sortKey: 'changed_at',
      width: 190,
      priority: 'detail',
      render: (value: string) => <AdminTime value={value} mode="relative" />,
    },
  ];

  const knownSourceValues = (stats?.sources ?? [])
    .filter((source) => source.boards > 0)
    .map((source) => source.source);
  const sourceOptions = [
    { value: '', label: 'All sources' },
    ...knownSourceValues.map((source) => ({ value: source, label: source })),
    ...(filters.source && !knownSourceValues.includes(filters.source)
      ? [{ value: filters.source, label: filters.source }]
      : []),
  ];

  const filtered = Boolean(filters.search || filters.source || filters.minDays);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Boards"
        description={`The company job boards the pipeline fetches. A board that stays unverified for ${RETIRE_AFTER_DAYS} days (24 for Workable) and misses recent runs is retired, and its jobs are deactivated.`}
      />

      <AdminCard
        title="By source"
        description={
          stats ? `${stats.total_boards.toLocaleString('en-US')} boards in total` : undefined
        }
        flush
      >
        {stats ? (
          <AdminTable
            dataSource={stats.sources}
            columns={sourceColumns}
            rowKey="source"
            size="small"
            bordered={false}
            emptyText="No boards have been fetched yet."
          />
        ) : (
          <p role="alert" className="text-danger-text px-5 py-4 text-sm">
            Source totals could not be loaded.
          </p>
        )}
      </AdminCard>

      <AdminCard
        title="All boards"
        description="Oldest verification first, so problems surface at the top"
        flush
      >
        <div className="border-border border-b px-5 py-4">
          <FilterForm
            action="/admin/boards"
            active={filtered}
            preserve={{
              sort_by: filters.sortBy !== 'last_verified_at' ? filters.sortBy : undefined,
              sort_order: filters.sortOrder !== 'asc' ? filters.sortOrder : undefined,
            }}
          >
            <FilterText
              name="search"
              label="Company"
              defaultValue={filters.search}
              placeholder="Board slug"
              search
            />
            <FilterSelect
              name="source"
              label="Source"
              defaultValue={filters.source}
              options={sourceOptions}
            />
            <FilterSelect
              name="min_days"
              label="Unverified for"
              defaultValue={filters.minDays}
              options={UNVERIFIED_OPTIONS}
              className="w-36"
            />
          </FilterForm>
        </div>
        {boards ? (
          <AdminTable
            dataSource={boards.items}
            columns={boardColumns}
            rowKey={(board) => `${board.source}:${board.company_slug}`}
            size="small"
            bordered={false}
            sort={{
              by: filters.sortBy,
              order: filters.sortOrder,
              defaultOrder: 'asc',
              buildSortUrl: (by: string, order: AdminSortOrder) =>
                boardsUrl(filters, { sortBy: by, sortOrder: order, page: 1 }),
            }}
            pagination={{
              current: filters.page,
              pageSize,
              total: boards.total,
              buildPageUrl: (page) => boardsUrl(filters, { page }),
            }}
            emptyText={filtered ? 'No boards match these filters.' : 'No boards yet.'}
          />
        ) : (
          <p role="alert" className="text-danger-text px-5 py-4 text-sm">
            Boards could not be loaded. Reset the filters and try again.
          </p>
        )}
      </AdminCard>
    </div>
  );
}
