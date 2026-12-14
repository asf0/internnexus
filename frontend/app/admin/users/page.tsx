'use client';

import { useState, useEffect, useCallback, useRef } from 'react';
import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { Search, Download, Loader2 } from 'lucide-react';
import { Button, Input, PageHeader } from '@/components/ui';
import { SingleSelect } from '@/components/ui/SingleSelect';
import {
  fetchUsers,
  exportUsers,
  type AdminUser,
  type PaginatedResponse,
} from '@/app/actions/admin';
import { AdminCard, AdminTable, AdminTag, AdminTime, useAdminMessage } from '@/components/admin/ui';
import type { AdminColumn, AdminSortOrder } from '@/components/admin/ui';

const PAGE_SIZE = 20;
const SEARCH_DEBOUNCE_MS = 350;
const SORT_KEYS = new Set(['created_at', 'email', 'name']);

const adminOptions = [
  { value: 'all', label: 'Everyone' },
  { value: 'true', label: 'Admins' },
  { value: 'false', label: 'Non-admins' },
];

const PROVIDER_LABELS: Record<string, string> = { github: 'GitHub', google: 'Google' };

export default function AdminUsersPage() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const message = useAdminMessage();

  const [loading, setLoading] = useState(true);
  const [data, setData] = useState<PaginatedResponse<AdminUser> | null>(null);
  const [isExporting, setIsExporting] = useState(false);

  const page = Math.max(1, Number.parseInt(searchParams.get('page') || '1', 10) || 1);
  const search = searchParams.get('search') || '';
  const isAdminFilter = searchParams.get('is_admin') || 'all';
  const requestedSort = searchParams.get('sort_by') || '';
  const sortBy = SORT_KEYS.has(requestedSort) ? requestedSort : 'created_at';
  const sortOrder: AdminSortOrder = searchParams.get('sort_order') === 'asc' ? 'asc' : 'desc';

  const [searchText, setSearchText] = useState(search);
  // See the jobs list: a URL change this page made must not reset the box.
  const pushedSearch = useRef(search);

  useEffect(() => {
    if (pushedSearch.current === search) return;
    pushedSearch.current = search;
    setSearchText(search);
  }, [search]);

  const buildUrl = useCallback(
    (changes: Record<string, string | null>, resetPage = true) => {
      const params = new URLSearchParams(searchParams.toString());
      for (const [key, value] of Object.entries(changes)) {
        if (value === null || value === '' || (key === 'is_admin' && value === 'all')) {
          params.delete(key);
        } else {
          params.set(key, value);
        }
      }
      if (resetPage) params.delete('page');
      const query = params.toString();
      return query ? `/admin/users?${query}` : '/admin/users';
    },
    [searchParams]
  );

  useEffect(() => {
    const next = searchText.trim();
    if (next === search) return;
    const timer = window.setTimeout(() => {
      pushedSearch.current = next;
      router.replace(buildUrl({ search: next }));
    }, SEARCH_DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [searchText, search, buildUrl, router]);

  const loadUsers = useCallback(async () => {
    setLoading(true);
    const result = await fetchUsers({
      page,
      pageSize: PAGE_SIZE,
      search,
      isAdmin: isAdminFilter !== 'all' ? isAdminFilter === 'true' : undefined,
      sortBy,
      sortOrder,
    });

    if (result.data) {
      setData(result.data);
    } else {
      message.error(result.error || 'Failed to load users');
    }
    setLoading(false);
  }, [page, search, isAdminFilter, sortBy, sortOrder, message]);

  useEffect(() => {
    loadUsers();
  }, [loadUsers]);

  const handleExport = async () => {
    setIsExporting(true);
    const result = await exportUsers();
    if (result.data) {
      const blob = new Blob([result.data], { type: 'text/csv' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = 'users.csv';
      a.click();
      URL.revokeObjectURL(url);
    } else {
      message.error(result.error || 'Failed to export users');
    }
    setIsExporting(false);
  };

  const columns: AdminColumn<AdminUser>[] = [
    {
      title: 'Email',
      dataIndex: 'email',
      key: 'email',
      sortKey: 'email',
      priority: 'primary',
      mobileLabel: 'User',
      ellipsis: true,
      render: (email: string, record: AdminUser) => (
        <Link
          href={`/admin/users/${record.id}`}
          className="text-accent-text font-medium hover:underline"
          title={email}
        >
          {email}
        </Link>
      ),
    },
    {
      title: 'Name',
      dataIndex: 'name',
      key: 'name',
      sortKey: 'name',
      ellipsis: true,
      priority: 'secondary',
      render: (name: string | null) => (
        <span className="text-foreground-secondary">{name || '—'}</span>
      ),
    },
    {
      title: 'Role',
      dataIndex: 'admin_role',
      key: 'admin_role',
      width: 130,
      priority: 'secondary',
      render: (role: string | null) => {
        if (!role) return <span className="text-foreground-muted">User</span>;
        return (
          <AdminTag color={role === 'super_admin' ? 'gold' : 'blue'}>
            {role === 'super_admin' ? 'Super admin' : 'Admin'}
          </AdminTag>
        );
      },
    },
    {
      title: 'Sign-in',
      dataIndex: 'provider',
      key: 'provider',
      width: 100,
      priority: 'detail',
      render: (provider: string | null) =>
        provider ? (
          (PROVIDER_LABELS[provider] ?? provider)
        ) : (
          <span className="text-foreground-muted">—</span>
        ),
    },
    {
      title: 'Status',
      dataIndex: 'is_active',
      key: 'is_active',
      width: 100,
      priority: 'secondary',
      render: (active: boolean) => (
        <AdminTag color={active ? 'success' : 'error'}>
          {active ? 'Active' : 'Deactivated'}
        </AdminTag>
      ),
    },
    {
      title: 'Joined',
      dataIndex: 'created_at',
      key: 'created_at',
      sortKey: 'created_at',
      width: 140,
      priority: 'detail',
      render: (date: string) => <AdminTime value={date} mode="relative" />,
    },
  ];

  const filtered = Boolean(search || isAdminFilter !== 'all');

  return (
    <div>
      <PageHeader
        title="Users"
        description={
          data ? `${data.total.toLocaleString('en-US')} users match` : 'Everyone with an account'
        }
        className="mb-6"
        actions={
          <Button variant="outline" size="sm" onClick={handleExport} disabled={isExporting}>
            {isExporting ? (
              <Loader2 className="h-4 w-4 animate-spin" />
            ) : (
              <Download className="h-4 w-4" />
            )}
            {isExporting ? 'Exporting…' : 'Export CSV'}
          </Button>
        }
      />

      <AdminCard className="mb-4">
        <div className="grid grid-cols-1 items-end gap-3 sm:grid-cols-[minmax(0,22rem)_12rem_auto]">
          <div className="min-w-0">
            <Input
              placeholder="Search email or name"
              aria-label="Search email or name"
              value={searchText}
              onChange={(e) => setSearchText(e.target.value)}
              icon={Search}
            />
          </div>
          <SingleSelect
            options={adminOptions}
            value={isAdminFilter}
            onChange={(value) => router.push(buildUrl({ is_admin: value }))}
            placeholder="Role"
            ariaLabel="Filter by role"
          />
          {filtered && (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => router.push('/admin/users')}
              className="justify-self-start"
            >
              Clear filters
            </Button>
          )}
        </div>
      </AdminCard>

      <AdminTable
        dataSource={data?.items || []}
        columns={columns}
        rowKey="id"
        loading={loading}
        sort={{
          by: sortBy,
          order: sortOrder,
          buildSortUrl: (by, order) => buildUrl({ sort_by: by, sort_order: order }),
        }}
        pagination={
          data
            ? {
                current: page,
                pageSize: PAGE_SIZE,
                total: data.total,
                buildPageUrl: (p) => {
                  const params = new URLSearchParams(searchParams.toString());
                  params.set('page', String(p));
                  return `/admin/users?${params.toString()}`;
                },
              }
            : false
        }
        size="small"
        emptyText={filtered ? 'No users match these filters.' : 'No users yet.'}
      />
    </div>
  );
}
