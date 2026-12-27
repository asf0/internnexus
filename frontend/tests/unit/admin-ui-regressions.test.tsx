import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

const fetchDayClickStats = vi.fn();
vi.mock('@/app/actions/admin', () => ({
  fetchDayClickStats: (...args: unknown[]) => fetchDayClickStats(...args),
}));

import DayDetailModal from '@/components/admin/DayDetailModal';
import {
  FilterDate,
  FilterForm,
  FilterSelect,
  FilterText,
} from '@/components/admin/ui/AdminFilters';
import { AdminPopconfirm } from '@/components/admin/ui/AdminPopconfirm';

function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

afterEach(() => {
  cleanup();
  fetchDayClickStats.mockReset();
});

describe('DayDetailModal', () => {
  it('ignores stale responses when date changes mid-flight and recovers from rejections', async () => {
    const reqA = deferred<unknown>();
    const reqB = deferred<unknown>();
    fetchDayClickStats.mockReturnValueOnce(reqA.promise).mockReturnValueOnce(reqB.promise);

    const { rerender } = render(<DayDetailModal isOpen onClose={vi.fn()} date="2026-12-01" />);
    rerender(<DayDetailModal isOpen onClose={vi.fn()} date="2026-12-02" />);

    await act(async () => {
      reqB.resolve({
        data: {
          date: '2026-12-02',
          total_clicks: 42,
          unique_jobs: 5,
          unique_users: 3,
          anonymous_clicks: 1,
          clicks_by_hour: [],
          top_jobs: [],
        },
      });
      await reqB.promise;
    });
    expect(screen.getByText('42')).toBeInTheDocument();

    // Now the older request for Dec 1 resolves; it must NOT overwrite Dec 2's metrics.
    await act(async () => {
      reqA.resolve({
        data: {
          date: '2026-12-01',
          total_clicks: 999,
          unique_jobs: 1,
          unique_users: 1,
          anonymous_clicks: 0,
          clicks_by_hour: [],
          top_jobs: [],
        },
      });
      await reqA.promise;
    });
    expect(screen.getByText('42')).toBeInTheDocument();
    expect(screen.queryByText('999')).not.toBeInTheDocument();

    // Rejection clears loading and surfaces error instead of spinning forever.
    fetchDayClickStats.mockRejectedValueOnce(new Error('network down'));
    rerender(<DayDetailModal isOpen onClose={vi.fn()} date="2026-12-03" />);
    expect(await screen.findByText('Failed to load click statistics')).toBeInTheDocument();
  });
});

describe('AdminFilters', () => {
  it('resyncs uncontrolled text, select, and date inputs when defaultValue changes on soft Reset', () => {
    const { rerender } = render(
      <FilterForm action="/admin/audit-log" active>
        <FilterText name="search" label="Search" defaultValue="alice" />
        <FilterSelect
          name="status"
          label="Status"
          defaultValue="active"
          options={[
            { value: '', label: 'All' },
            { value: 'active', label: 'Active' },
          ]}
        />
        <FilterDate name="since" label="Since" defaultValue="2026-12-01" />
      </FilterForm>
    );

    expect(screen.getByLabelText('Search')).toHaveValue('alice');
    expect(screen.getByLabelText('Status')).toHaveValue('active');
    expect(screen.getByLabelText('Since')).toHaveValue('2026-12-01');

    rerender(
      <FilterForm action="/admin/audit-log" active={false}>
        <FilterText name="search" label="Search" defaultValue="" />
        <FilterSelect
          name="status"
          label="Status"
          defaultValue=""
          options={[
            { value: '', label: 'All' },
            { value: 'active', label: 'Active' },
          ]}
        />
        <FilterDate name="since" label="Since" defaultValue="" />
      </FilterForm>
    );

    expect(screen.getByLabelText('Search')).toHaveValue('');
    expect(screen.getByLabelText('Status')).toHaveValue('');
    expect(screen.getByLabelText('Since')).toHaveValue('');
  });
});

describe('AdminPopconfirm', () => {
  it('renders block description inside a div (not <p>) and prevents double-submit while pending', async () => {
    const pending = deferred<void>();
    const onConfirm = vi.fn(() => pending.promise);

    render(
      <AdminPopconfirm
        title="Delete user?"
        description={
          <div>
            <p>Line one</p>
            <p>Line two</p>
          </div>
        }
        onConfirm={onConfirm}
        okText="Delete"
      >
        <button type="button">Open</button>
      </AdminPopconfirm>
    );

    fireEvent.click(screen.getByRole('button', { name: 'Open' }));
    const lineOne = screen.getByText('Line one');
    // Outer description wrapper must be a <div>, not a <p> containing <div>/<p>.
    expect(lineOne.parentElement?.parentElement?.tagName).toBe('DIV');

    const confirmBtn = screen.getByRole('button', { name: 'Delete' });
    const cancelBtn = screen.getByRole('button', { name: 'Cancel' });
    fireEvent.click(confirmBtn);
    fireEvent.click(confirmBtn);

    expect(onConfirm).toHaveBeenCalledTimes(1);
    expect(confirmBtn).toBeDisabled();
    expect(cancelBtn).toBeDisabled();

    await act(async () => {
      pending.resolve();
      await pending.promise;
    });

    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });
});
