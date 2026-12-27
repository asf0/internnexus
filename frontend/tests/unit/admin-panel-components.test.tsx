import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';

const refresh = vi.fn();
vi.mock('next/navigation', () => ({ useRouter: () => ({ refresh, push: vi.fn() }) }));

const triggerPipelineRun = vi.fn();
const revokeMcpKey = vi.fn();
vi.mock('@/app/actions/admin', () => ({
  triggerPipelineRun: (...args: unknown[]) => triggerPipelineRun(...args),
  revokeMcpKey: (...args: unknown[]) => revokeMcpKey(...args),
}));

import { AdminTable, AdminToastProvider, type AdminColumn } from '@/components/admin/ui';
import { RankedBars } from '@/components/admin/charts/RankedBars';
import { KpiTile } from '@/components/admin/KpiTile';
import { HealthStrip } from '@/components/admin/HealthStrip';
import RunPipelineModal from '@/app/admin/pipeline/RunPipelineModal';
import McpKeysClient from '@/app/admin/mcp-keys/McpKeysClient';
import type { AdminMcpKey } from '@/app/actions/admin';

afterEach(cleanup);

describe('AdminTable sorting', () => {
  interface Row {
    readonly id: string;
    readonly name: string;
  }
  const columns: AdminColumn<Row>[] = [
    { title: 'Name', dataIndex: 'name', key: 'name', sortKey: 'name' },
    { title: 'Id', dataIndex: 'id', key: 'id' },
  ];
  const buildSortUrl = (by: string, order: string) => `/x?sort_by=${by}&sort_order=${order}`;

  it('makes sortable headers links that flip the active order', () => {
    render(
      <AdminTable<Row>
        dataSource={[{ id: '1', name: 'a' }]}
        columns={columns}
        rowKey="id"
        sort={{ by: 'name', order: 'asc', buildSortUrl }}
      />
    );
    const header = screen.getByRole('columnheader', { name: /Name/ });
    expect(header).toHaveAttribute('aria-sort', 'ascending');
    expect(within(header).getByRole('link')).toHaveAttribute(
      'href',
      '/x?sort_by=name&sort_order=desc'
    );
    // Columns without a sort key stay plain text.
    expect(within(screen.getByRole('columnheader', { name: 'Id' })).queryByRole('link')).toBeNull();
  });

  it('starts an inactive column in its default order', () => {
    render(
      <AdminTable<Row>
        dataSource={[]}
        columns={columns}
        rowKey="id"
        sort={{ by: 'other', order: 'asc', buildSortUrl, defaultOrder: 'asc' }}
      />
    );
    const header = screen.getByRole('columnheader', { name: /Name/ });
    expect(header).not.toHaveAttribute('aria-sort');
    expect(within(header).getByRole('link')).toHaveAttribute(
      'href',
      '/x?sort_by=name&sort_order=asc'
    );
  });
});

describe('RankedBars', () => {
  it('folds rows past the limit into Other and keeps values as text', () => {
    render(
      <RankedBars
        limit={2}
        items={[
          { key: 'a', label: 'Alpha', value: 5 },
          { key: 'b', label: 'Beta', value: 10 },
          { key: 'c', label: 'Gamma', value: 1 },
          { key: 'd', label: 'Delta', value: 2 },
        ]}
      />
    );
    const rows = screen.getAllByRole('listitem').map((item) => item.textContent);
    expect(rows).toEqual(['Beta10', 'Alpha5', 'Other (2)3']);
  });

  it('shows the empty text with no items', () => {
    render(<RankedBars items={[]} emptyText="Nothing here" />);
    expect(screen.getByText('Nothing here')).toBeInTheDocument();
  });
});

describe('KpiTile', () => {
  it('shows the change against the previous period', () => {
    render(<KpiTile title="Clicks" value={150} previous={100} />);
    expect(screen.getByText('+50%')).toBeInTheDocument();
  });

  it('says there is no baseline instead of an infinite change', () => {
    render(<KpiTile title="Clicks" value={5} previous={0} />);
    expect(screen.getByText(/No data for previous 7 days/)).toBeInTheDocument();
  });
});

describe('HealthStrip', () => {
  it('gives each state a text label, not only a colour', () => {
    render(
      <HealthStrip
        readings={[
          { key: 'a', title: 'Pipeline', level: 'bad', value: 'Failed', detail: 'x', href: '/p' },
          { key: 'b', title: 'Boards', level: 'ok', value: 'Fine', detail: 'y', href: '/b' },
        ]}
      />
    );
    expect(screen.getByText('1 item needs attention')).toBeInTheDocument();
    expect(screen.getByText('Problem')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Pipeline/ })).toHaveAttribute('href', '/p');
  });
});

describe('RunPipelineModal', () => {
  // Braces: vitest would call a returned mock as this hook's teardown.
  beforeEach(() => {
    triggerPipelineRun.mockReset();
  });

  it('queues a full run with the chosen options', async () => {
    triggerPipelineRun.mockResolvedValue({ data: { id: 'cmd-1' } });
    const onQueued = vi.fn();
    render(<RunPipelineModal isOpen onClose={vi.fn()} onQueued={onQueued} />);

    fireEvent.click(screen.getByLabelText(/Dry run/));
    fireEvent.change(screen.getByLabelText(/Job limit/), { target: { value: '50' } });
    fireEvent.click(screen.getByRole('button', { name: 'Queue run' }));

    await waitFor(() => expect(onQueued).toHaveBeenCalled());
    expect(triggerPipelineRun).toHaveBeenCalledWith({
      step: null,
      dry_run: true,
      process_all: false,
      test_mode: false,
      limit: 50,
    });
  });

  it('recovers when the request itself fails', async () => {
    triggerPipelineRun.mockRejectedValue(new Error('network down'));
    const onQueued = vi.fn();
    render(<RunPipelineModal isOpen onClose={vi.fn()} onQueued={onQueued} />);

    fireEvent.click(screen.getByRole('button', { name: 'Queue run' }));

    expect(await screen.findByText(/could not be queued/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Queue run' })).toBeEnabled();
    expect(onQueued).not.toHaveBeenCalled();
  });

  it('rejects a limit that is not a positive whole number', () => {
    render(<RunPipelineModal isOpen onClose={vi.fn()} onQueued={vi.fn()} />);
    fireEvent.change(screen.getByLabelText(/Job limit/), { target: { value: '0' } });
    expect(screen.getByText('Enter a whole number of 1 or more.')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Queue run' })).toBeDisabled();
  });

  it('shows the server error and stays open', async () => {
    triggerPipelineRun.mockResolvedValue({ error: 'Invalid step' });
    const onQueued = vi.fn();
    render(<RunPipelineModal isOpen onClose={vi.fn()} onQueued={onQueued} />);
    fireEvent.click(screen.getByRole('button', { name: 'Queue run' }));
    expect(await screen.findByText('Invalid step')).toBeInTheDocument();
    expect(onQueued).not.toHaveBeenCalled();
  });
});

describe('McpKeysClient', () => {
  const key = (overrides: Partial<AdminMcpKey>): AdminMcpKey => ({
    id: 'key-1',
    name: 'Laptop agent',
    key_prefix: 'inx_abc',
    user_id: 'user-1',
    user_email: 'ada@example.com',
    user_name: 'Ada',
    created_at: '2026-12-01T00:00:00Z',
    expires_at: '2027-12-01T00:00:00Z',
    last_used_at: null,
    revoked_at: null,
    status: 'active',
    calls_30d: 12,
    failed_30d: 1,
    ...overrides,
  });

  beforeEach(() => {
    revokeMcpKey.mockReset();
    refresh.mockReset();
  });

  it('revokes an active key after confirmation and refreshes', async () => {
    revokeMcpKey.mockResolvedValue({ data: key({ status: 'revoked' }) });
    render(
      <AdminToastProvider>
        <McpKeysClient
          keys={{ items: [key({})], total: 1, page: 1, page_size: 20, total_pages: 1 }}
          filters={{ search: '', status: '', page: 1 }}
          pageSize={20}
        />
      </AdminToastProvider>
    );
    expect(screen.getByText('1 failed')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Revoke/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Revoke key' }));
    await waitFor(() => expect(revokeMcpKey).toHaveBeenCalledWith('key-1'));
    await waitFor(() => expect(refresh).toHaveBeenCalled());
  });

  it('offers no revoke action for keys that are already revoked', () => {
    render(
      <AdminToastProvider>
        <McpKeysClient
          keys={{
            items: [key({ status: 'revoked', revoked_at: '2026-12-10T00:00:00Z' })],
            total: 1,
            page: 1,
            page_size: 20,
            total_pages: 1,
          }}
          filters={{ search: '', status: '', page: 1 }}
          pageSize={20}
        />
      </AdminToastProvider>
    );
    expect(screen.queryByRole('button', { name: /Revoke/ })).toBeNull();
  });

  it('recovers cleanly and re-enables Revoke when revokeMcpKey rejects', async () => {
    revokeMcpKey.mockRejectedValueOnce(new Error('network down'));
    render(
      <AdminToastProvider>
        <McpKeysClient
          keys={{ items: [key({})], total: 1, page: 1, page_size: 20, total_pages: 1 }}
          filters={{ search: '', status: '', page: 1 }}
          pageSize={20}
        />
      </AdminToastProvider>
    );

    fireEvent.click(screen.getByRole('button', { name: /Revoke/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Revoke key' }));

    expect(await screen.findByText('The key could not be revoked')).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(screen.getByRole('button', { name: /Revoke/ })).toBeEnabled();
  });
});
