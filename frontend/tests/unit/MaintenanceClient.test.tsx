import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';

const refresh = vi.fn();
vi.mock('next/navigation', () => ({ useRouter: () => ({ refresh }) }));

const setMaintenanceMode = vi.fn();
vi.mock('@/app/actions/admin', () => ({
  setMaintenanceMode: (...args: unknown[]) => setMaintenanceMode(...args),
}));

import MaintenanceClient from '@/app/admin/maintenance/MaintenanceClient';
import { AdminToastProvider } from '@/components/admin/ui';

function renderClient(enabled: boolean, message: string | null = null) {
  return render(
    <AdminToastProvider>
      <MaintenanceClient initialStatus={{ enabled, message, updated_at: null }} />
    </AdminToastProvider>
  );
}

describe('MaintenanceClient', () => {
  beforeEach(() => {
    setMaintenanceMode.mockReset();
    refresh.mockReset();
  });

  afterEach(() => {
    cleanup();
  });

  it('asks for confirmation before enabling, then sends the trimmed message', async () => {
    setMaintenanceMode.mockResolvedValue({ data: { enabled: true, message: 'DB work' } });
    renderClient(false);

    fireEvent.change(screen.getByLabelText(/Message shown to visitors/), {
      target: { value: '  DB work  ' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Enable maintenance mode' }));
    expect(setMaintenanceMode).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'Enable' }));
    await waitFor(() => expect(setMaintenanceMode).toHaveBeenCalledWith(true, 'DB work'));
    await waitFor(() => expect(screen.getByText('Site is offline')).toBeDefined());
    expect(refresh).toHaveBeenCalled();
  });

  it('disables without confirmation', async () => {
    setMaintenanceMode.mockResolvedValue({ data: { enabled: false, message: null } });
    renderClient(true, 'Migrating');

    fireEvent.click(screen.getByRole('button', { name: 'Disable maintenance mode' }));
    await waitFor(() => expect(setMaintenanceMode).toHaveBeenCalledWith(false, 'Migrating'));
    await waitFor(() => expect(screen.getByText('Site is live')).toBeDefined());
  });

  it('keeps the current state and shows the error when saving fails', async () => {
    setMaintenanceMode.mockResolvedValue({ error: 'Forbidden' });
    renderClient(true);

    fireEvent.click(screen.getByRole('button', { name: 'Disable maintenance mode' }));
    await waitFor(() => expect(screen.getByText('Forbidden')).toBeDefined());
    expect(screen.getByText('Site is offline')).toBeDefined();
    expect(refresh).not.toHaveBeenCalled();
  });
});
