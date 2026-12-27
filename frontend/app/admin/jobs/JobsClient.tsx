'use client';

import { useState, useEffect, useCallback, useRef } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { Search, Plus } from 'lucide-react';
import Link from 'next/link';
import { Input, Button, PageHeader } from '@/components/ui';
import { SingleSelect } from '@/components/ui/SingleSelect';
import { BulkActionsBar } from '@/components/admin/BulkActionsBar';
import CreateJobModal from '@/components/admin/CreateJobModal';
import { bulkJobAction, type AdminJob, type PaginatedResponse } from '@/app/actions/admin';
import {
  AdminCard,
  AdminTable,
  AdminTag,
  AdminTime,
  useAdminMessage,
  useAdminNavigation,
} from '@/components/admin/ui';
import type { AdminColumn, AdminRowSelection, AdminSortOrder } from '@/components/admin/ui';
import {
  JOB_TYPE_OPTIONS,
  WORK_MODE_OPTIONS,
  jobTypeColor,
  jobTypeLabel,
  workModeColor,
  workModeLabel,
} from '@/lib/admin-utils';

const SEARCH_DEBOUNCE_MS = 350;

const activeOptions = [
  { value: 'all', label: 'Active and inactive' },
  { value: 'true', label: 'Active only' },
  { value: 'false', label: 'Inactive only' },
];

const jobTypeFilterOptions = [{ value: '', label: 'Any type' }, ...JOB_TYPE_OPTIONS];
const workModeFilterOptions = [{ value: '', label: 'Any work mode' }, ...WORK_MODE_OPTIONS];

export interface JobsFilters {
  readonly page: number;
  readonly search: string;
  readonly company: string;
  readonly category: string;
  /** 'all', 'true' or 'false'. */
  readonly isActive: string;
  readonly jobType: string;
  readonly workMode: string;
  readonly sortBy: string;
  readonly sortOrder: AdminSortOrder;
}

interface JobsClientProps {
  readonly jobs: { data?: PaginatedResponse<AdminJob>; error?: string };
  readonly categories: readonly string[];
  readonly filters: JobsFilters;
  readonly pageSize: number;
}

export default function JobsClient({ jobs, categories, filters, pageSize }: JobsClientProps) {
  const router = useRouter();
  const searchParams = useSearchParams();
  const message = useAdminMessage();
  const navigation = useAdminNavigation();

  const data = jobs.data ?? null;
  const [selectedRowKeys, setSelectedRowKeys] = useState<React.Key[]>([]);
  const [isCreateModalOpen, setIsCreateModalOpen] = useState(false);

  const { page, search, company, category, isActive, jobType, workMode, sortBy, sortOrder } =
    filters;

  // Every change goes through the admin transition so the table shows that the
  // server is loading the new view; the router is the fallback outside the shell.
  // Depend on the stable navigate, not the context value, which changes with
  // `pending`: the debounced search effect depends on `go`.
  const navigate = navigation?.navigate;
  const go = useCallback(
    (href: string, replace = false) => {
      if (navigate) navigate(href, { replace });
      else if (replace) router.replace(href, { scroll: false });
      else router.push(href, { scroll: false });
    },
    [navigate, router]
  );
  const reload = () => (navigation ? navigation.refresh() : router.refresh());

  // Text boxes update the URL as the admin types (debounced); the URL stays the
  // single source of truth so a filtered view can be shared or reloaded.
  const [searchText, setSearchText] = useState(search);
  const [companyText, setCompanyText] = useState(company);
  // The values this page last wrote to the URL. A URL change we caused must
  // not overwrite the boxes, or keys typed while it was in flight are lost.
  const pushedText = useRef({ search, company });

  const queryKey = searchParams.toString();

  useEffect(() => {
    setSelectedRowKeys([]);
  }, [queryKey, page, search, company, category, isActive, jobType, workMode, sortBy, sortOrder]);

  useEffect(() => {
    if (pushedText.current.search === search && pushedText.current.company === company) return;
    // Back/forward, a link or "Clear filters" changed the URL: follow it.
    pushedText.current = { search, company };
    setSearchText(search);
    setCompanyText(company);
  }, [search, company]);

  const buildUrl = useCallback(
    (changes: Record<string, string | null>, resetPage = true) => {
      const params = new URLSearchParams(searchParams.toString());
      for (const [key, value] of Object.entries(changes)) {
        if (value === null || value === '' || (key === 'is_active' && value === 'all')) {
          params.delete(key);
        } else {
          params.set(key, value);
        }
      }
      if (resetPage) params.delete('page');
      const query = params.toString();
      return query ? `/admin/jobs?${query}` : '/admin/jobs';
    },
    [searchParams]
  );

  useEffect(() => {
    if (searchText.trim() === search && companyText.trim() === company) return;
    const timer = window.setTimeout(() => {
      const next = { search: searchText.trim(), company: companyText.trim() };
      pushedText.current = next;
      go(buildUrl(next), true);
    }, SEARCH_DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [searchText, companyText, search, company, buildUrl, go]);

  const filtered = Boolean(
    search || company || category || isActive !== 'all' || jobType || workMode
  );

  const handleBulkAction = async (action: 'activate' | 'deactivate') => {
    if (selectedRowKeys.length === 0) return;

    const result = await bulkJobAction(selectedRowKeys as string[], action);

    if (result.data) {
      const verb = action === 'activate' ? 'Activated' : 'Deactivated';
      message.success(`${verb} ${result.data.affected_count} jobs`);
      setSelectedRowKeys([]);
      reload();
    } else {
      message.error(result.error || `Failed to ${action} jobs`);
    }
  };

  const categoryOptions = [
    { value: '', label: 'Any category' },
    ...categories.map((name) => ({ value: name, label: name })),
    // Keep a category from the URL selectable even if the list has not loaded.
    ...(category && !categories.includes(category) ? [{ value: category, label: category }] : []),
  ];

  const columns: AdminColumn<AdminJob>[] = [
    {
      title: 'Title',
      dataIndex: 'title',
      key: 'title',
      sortKey: 'title',
      priority: 'primary',
      mobileLabel: 'Job',
      ellipsis: true,
      // No fixed width: the title takes whatever the fixed columns leave.
      render: (_value: string, record: AdminJob) => (
        <Link
          href={`/admin/jobs/${record.id}`}
          className="text-accent-text font-medium hover:underline"
          title={record.title}
        >
          {record.title}
        </Link>
      ),
    },
    {
      title: 'Company',
      dataIndex: 'company',
      key: 'company',
      sortKey: 'company',
      ellipsis: true,
      width: 140,
      priority: 'secondary',
    },
    {
      title: 'Location',
      dataIndex: 'location',
      key: 'location',
      ellipsis: true,
      width: 130,
      priority: 'detail',
      render: (value: string) => value || '—',
    },
    {
      title: 'Category',
      dataIndex: 'job_category',
      key: 'job_category',
      width: 140,
      ellipsis: true,
      priority: 'detail',
      render: (value: string | null) => (value ? <AdminTag color="blue">{value}</AdminTag> : '—'),
    },
    {
      title: 'Type',
      dataIndex: 'job_type',
      key: 'job_type',
      width: 110,
      priority: 'detail',
      render: (value: string | null) =>
        value ? <AdminTag color={jobTypeColor(value)}>{jobTypeLabel(value)}</AdminTag> : '—',
    },
    {
      title: 'Work mode',
      dataIndex: 'work_mode',
      key: 'work_mode',
      width: 110,
      priority: 'detail',
      render: (value: string | null) =>
        value ? <AdminTag color={workModeColor(value)}>{workModeLabel(value)}</AdminTag> : '—',
    },
    {
      title: 'Status',
      dataIndex: 'is_active',
      key: 'is_active',
      width: 95,
      priority: 'secondary',
      render: (value: boolean) => (
        <AdminTag color={value ? 'success' : 'default'}>{value ? 'Active' : 'Inactive'}</AdminTag>
      ),
    },
    {
      title: 'Clicks',
      dataIndex: 'click_count',
      key: 'click_count',
      sortKey: 'click_count',
      width: 90,
      align: 'right',
      priority: 'detail',
      render: (value: number) => (
        <span className="tabular-nums">{value.toLocaleString('en-US')}</span>
      ),
    },
    {
      title: 'Posted',
      dataIndex: 'posted_at',
      key: 'posted_at',
      sortKey: 'posted_at',
      width: 120,
      priority: 'detail',
      render: (value: string | null) => <AdminTime value={value} mode="relative" fallback="—" />,
    },
  ];

  const rowSelection: AdminRowSelection = {
    selectedRowKeys,
    onChange: setSelectedRowKeys,
  };

  return (
    <div style={{ paddingBottom: selectedRowKeys.length > 0 ? 80 : 0 }}>
      <PageHeader
        title="Jobs"
        description={
          data
            ? `${data.total.toLocaleString('en-US')} jobs match`
            : 'Every job the site knows about'
        }
        className="mb-6"
        actions={
          <Button variant="primary" size="sm" onClick={() => setIsCreateModalOpen(true)}>
            <Plus className="h-4 w-4" />
            Create job
          </Button>
        }
      />

      <AdminCard className="mb-4">
        <div className="grid grid-cols-1 items-end gap-3 sm:grid-cols-2 lg:grid-cols-4 2xl:grid-cols-7">
          <div className="min-w-0 sm:col-span-2">
            <Input
              placeholder="Search title or company"
              aria-label="Search title or company"
              value={searchText}
              onChange={(e) => setSearchText(e.target.value)}
              icon={Search}
            />
          </div>
          <div className="min-w-0">
            <Input
              placeholder="Company"
              aria-label="Filter by company"
              value={companyText}
              onChange={(e) => setCompanyText(e.target.value)}
            />
          </div>
          <SingleSelect
            options={categoryOptions}
            value={category}
            onChange={(value) => go(buildUrl({ category: value }))}
            placeholder="Any category"
            ariaLabel="Filter by category"
          />
          <SingleSelect
            options={jobTypeFilterOptions}
            value={jobType}
            onChange={(value) => go(buildUrl({ job_type: value }))}
            placeholder="Any type"
            ariaLabel="Filter by job type"
          />
          <SingleSelect
            options={workModeFilterOptions}
            value={workMode}
            onChange={(value) => go(buildUrl({ work_mode: value }))}
            placeholder="Any work mode"
            ariaLabel="Filter by work mode"
          />
          <SingleSelect
            options={activeOptions}
            value={isActive}
            onChange={(value) => go(buildUrl({ is_active: value }))}
            placeholder="Status"
            ariaLabel="Filter by status"
          />
          {filtered && (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => go('/admin/jobs')}
              className="justify-self-start"
            >
              Clear filters
            </Button>
          )}
        </div>
      </AdminCard>

      {data ? (
        <AdminTable
          dataSource={data.items}
          columns={columns}
          rowKey="id"
          rowSelection={rowSelection}
          size="small"
          sort={{
            by: sortBy,
            order: sortOrder,
            buildSortUrl: (by, order) => buildUrl({ sort_by: by, sort_order: order }),
          }}
          pagination={{
            current: page,
            pageSize,
            total: data.total,
            buildPageUrl: (p) => {
              const params = new URLSearchParams(searchParams.toString());
              params.set('page', String(p));
              return `/admin/jobs?${params.toString()}`;
            },
          }}
          emptyText={filtered ? 'No jobs match these filters.' : 'No jobs yet.'}
        />
      ) : (
        <AdminCard>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p role="alert" className="text-danger-text text-sm">
              Jobs could not be loaded{jobs.error ? ` (${jobs.error})` : ''}.
              {filtered && ' If the filters are unusual, clear them.'}
            </p>
            <Button
              type="button"
              variant="secondary"
              size="sm"
              onClick={reload}
              disabled={navigation?.pending}
            >
              {navigation?.pending ? 'Trying again…' : 'Try again'}
            </Button>
          </div>
        </AdminCard>
      )}

      <BulkActionsBar
        selectedCount={selectedRowKeys.length}
        onActivate={() => handleBulkAction('activate')}
        onDeactivate={() => handleBulkAction('deactivate')}
        onClear={() => setSelectedRowKeys([])}
      />

      <CreateJobModal
        isOpen={isCreateModalOpen}
        onClose={() => setIsCreateModalOpen(false)}
        onSuccess={reload}
      />
    </div>
  );
}
