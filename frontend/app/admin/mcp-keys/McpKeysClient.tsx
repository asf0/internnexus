'use client';

import { useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { Ban } from 'lucide-react';
import { Button, PageHeader } from '@/components/ui';
import {
  AdminCard,
  AdminPopconfirm,
  AdminTable,
  AdminTag,
  AdminTime,
  FilterForm,
  FilterSelect,
  FilterText,
  useAdminMessage,
  type AdminColumn,
} from '@/components/admin/ui';
import { revokeMcpKey, type AdminMcpKey, type PaginatedResponse } from '@/app/actions/admin';

interface McpKeysFilters {
  readonly search: string;
  readonly status: string;
  readonly page: number;
}

interface McpKeysClientProps {
  readonly keys: PaginatedResponse<AdminMcpKey> | null;
  readonly filters: McpKeysFilters;
  readonly pageSize: number;
}

const STATUS_COLORS: Record<AdminMcpKey['status'], string> = {
  active: 'success',
  revoked: 'error',
  expired: 'default',
};

const statusOptions = [
  { value: '', label: 'Any status' },
  { value: 'active', label: 'Active' },
  { value: 'revoked', label: 'Revoked' },
  { value: 'expired', label: 'Expired' },
];

function keysUrl(filters: McpKeysFilters, page: number): string {
  const params = new URLSearchParams();
  if (filters.search) params.set('search', filters.search);
  if (filters.status) params.set('status', filters.status);
  if (page > 1) params.set('page', String(page));
  const query = params.toString();
  return query ? `/admin/mcp-keys?${query}` : '/admin/mcp-keys';
}

export default function McpKeysClient({ keys, filters, pageSize }: McpKeysClientProps) {
  const router = useRouter();
  const message = useAdminMessage();
  const [revokingId, setRevokingId] = useState<string | null>(null);

  const handleRevoke = async (key: AdminMcpKey) => {
    setRevokingId(key.id);
    try {
      const result = await revokeMcpKey(key.id);
      if (result.data) {
        message.success(`Revoked ${key.name}`);
        router.refresh();
      } else {
        message.error(result.error || 'The key could not be revoked');
      }
    } catch {
      message.error('The key could not be revoked');
    } finally {
      setRevokingId(null);
    }
  };

  const columns: AdminColumn<AdminMcpKey>[] = [
    {
      title: 'Key',
      dataIndex: 'name',
      key: 'name',
      priority: 'primary',
      ellipsis: true,
      render: (_: string, key: AdminMcpKey) => (
        <div className="min-w-0">
          <div className="text-foreground truncate font-medium">{key.name}</div>
          <div className="text-foreground-muted truncate font-mono text-xs">{key.key_prefix}…</div>
        </div>
      ),
    },
    {
      title: 'Owner',
      dataIndex: 'user_email',
      key: 'user_email',
      ellipsis: true,
      priority: 'secondary',
      render: (email: string, key: AdminMcpKey) => (
        <Link href={`/admin/users/${key.user_id}`} className="text-accent-text hover:underline">
          {email}
        </Link>
      ),
    },
    {
      title: 'Status',
      dataIndex: 'status',
      key: 'status',
      width: 100,
      priority: 'secondary',
      render: (status: AdminMcpKey['status']) => (
        <AdminTag color={STATUS_COLORS[status]}>{status}</AdminTag>
      ),
    },
    {
      title: 'Calls, 30 days',
      dataIndex: 'calls_30d',
      key: 'calls_30d',
      width: 130,
      align: 'right',
      priority: 'secondary',
      render: (calls: number, key: AdminMcpKey) => (
        <span className="tabular-nums">
          {calls.toLocaleString('en-US')}
          {key.failed_30d > 0 && (
            <span className="text-danger-text block text-xs">
              {key.failed_30d.toLocaleString('en-US')} failed
            </span>
          )}
        </span>
      ),
    },
    {
      title: 'Last used',
      dataIndex: 'last_used_at',
      key: 'last_used_at',
      width: 130,
      priority: 'detail',
      render: (value: string | null) => <AdminTime value={value} mode="relative" />,
    },
    {
      title: 'Expires',
      dataIndex: 'expires_at',
      key: 'expires_at',
      width: 130,
      priority: 'detail',
      render: (value: string, key: AdminMcpKey) =>
        key.revoked_at ? (
          <span className="text-foreground-muted">
            Revoked <AdminTime value={key.revoked_at} mode="relative" />
          </span>
        ) : (
          <AdminTime value={value} mode="relative" />
        ),
    },
    {
      title: 'Created',
      dataIndex: 'created_at',
      key: 'created_at',
      width: 200,
      priority: 'detail',
      render: (value: string) => <AdminTime value={value} />,
    },
    {
      title: '',
      key: 'actions',
      width: 110,
      align: 'right',
      priority: 'secondary',
      mobileLabel: 'Actions',
      render: (_: unknown, key: AdminMcpKey) =>
        key.status === 'active' ? (
          <AdminPopconfirm
            title={`Revoke ${key.name}?`}
            description={`Any agent using this key for ${key.user_email} stops working immediately. The owner can create a new key.`}
            okText="Revoke key"
            okButtonProps={{ danger: true, loading: revokingId === key.id }}
            onConfirm={() => handleRevoke(key)}
          >
            <Button variant="ghost" size="sm" disabled={revokingId === key.id}>
              <Ban className="h-4 w-4" />
              Revoke
            </Button>
          </AdminPopconfirm>
        ) : null,
    },
  ];

  const filtered = Boolean(filters.search || filters.status);

  return (
    <div className="space-y-6">
      <PageHeader
        title="MCP keys"
        description="Keys users created to connect AI agents. Revoke a key that is leaked or misbehaving."
        actions={
          <Link href="/admin/agent-usage" className="text-accent-text text-sm hover:underline">
            MCP usage
          </Link>
        }
      />
      <AdminCard flush>
        <div className="border-border border-b px-5 py-4">
          <FilterForm action="/admin/mcp-keys" active={filtered}>
            <FilterText
              name="search"
              label="Search"
              defaultValue={filters.search}
              placeholder="Owner email, key name or prefix"
              search
              className="w-72"
            />
            <FilterSelect
              name="status"
              label="Status"
              defaultValue={filters.status}
              options={statusOptions}
              className="w-36"
            />
          </FilterForm>
        </div>
        {keys ? (
          <AdminTable
            dataSource={keys.items}
            columns={columns}
            rowKey="id"
            size="small"
            bordered={false}
            pagination={{
              current: filters.page,
              pageSize,
              total: keys.total,
              buildPageUrl: (page) => keysUrl(filters, page),
            }}
            emptyText={
              filtered ? 'No keys match these filters.' : 'No one has created an MCP key yet.'
            }
          />
        ) : (
          <p role="alert" className="text-danger-text px-5 py-4 text-sm">
            MCP keys could not be loaded. Reset the filters and try again.
          </p>
        )}
      </AdminCard>
    </div>
  );
}
