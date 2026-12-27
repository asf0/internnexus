'use client';

import { useState, useEffect, useCallback, useRef } from 'react';
import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { Search, Download, Loader2 } from 'lucide-react';
import { Button, Input, PageHeader } from '@/components/ui';
import { SingleSelect } from '@/components/ui/SingleSelect';
import { exportUsers, type AdminUser, type PaginatedResponse } from '@/app/actions/admin';
import {
  AdminCard,
  AdminTable,
  AdminTag,
  AdminTime,
  useAdminMessage,
  useAdminNavigation,
} from '@/components/admin/ui';
import type { AdminColumn, AdminSortOrder } from '@/components/admin/ui';

const SEARCH_DEBOUNCE_MS = 350;

const adminOptions = [
  { value: 'all', label: 'Everyone' },
  { value: 'true', label: 'Admins' },
  { value: 'false', label: 'Non-admins' },
];

const PROVIDER_LABELS: Record<string, string> = { github: 'GitHub', google: 'Google' };

export interface UsersFilters {
  readonly page: number;
  readonly search: string;
  /** 'all', 'true' or 'false'. */
  readonly isAdmin: string;
  readonly sortBy: string;
  readonly sortOrder: AdminSortOrder;
}

interface UsersClientProps {
  readonly users: { data?: PaginatedResponse<AdminUser>; error?: string };
  readonly filters: UsersFilters;
  readonly pageSize: number;
}

export default function UsersClient({ users, filters, pageSize }: UsersClientProps) {
  const router = useRouter();
  const searchParams = useSearchParams();
  const message = useAdminMessage();
  const navigation = useAdminNavigation();

  const data = users.data ?? null;
  const [isExporting, setIsExporting] = useState(false);

  const { page, search, sortBy, sortOrder } = filters;
  const isAdminFilter = filters.isAdmin;

  // See the jobs list: changes go through the admin transition when available.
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
      go(buildUrl({ search: next }), true);
    }, SEARCH_DEBOUNCE_MS);
    return () => window.clearTimeout(timer);
  }, [searchText, search, buildUrl, go]);

  const handleExport = async () => {
    setIsExporting(true);
    try {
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
    } catch {
      message.error('Failed to export users');
    } finally {
      setIsExporting(false);
    }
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
            onChange={(value) => go(buildUrl({ is_admin: value }))}
            placeholder="Role"
            ariaLabel="Filter by role"
          />
          {filtered && (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => go('/admin/users')}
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
              return `/admin/users?${params.toString()}`;
            },
          }}
          size="small"
          emptyText={filtered ? 'No users match these filters.' : 'No users yet.'}
        />
      ) : (
        <AdminCard>
          <div className="flex flex-wrap items-center justify-between gap-3">
            <p role="alert" className="text-danger-text text-sm">
              Users could not be loaded{users.error ? ` (${users.error})` : ''}.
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
    </div>
  );
}
