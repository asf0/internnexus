import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { DangerZone } from '@/components/settings/DangerZone';
import { DELETE_CONFIRM_TEXT } from '@/lib/constants';

const deleteAccount = vi.hoisted(() => vi.fn());
vi.mock('@/app/actions/user', () => ({ deleteAccount }));

const replace = vi.fn();
const realLocation = window.location;

beforeEach(() => {
  Object.defineProperty(window, 'location', {
    configurable: true,
    value: { ...realLocation, replace },
  });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  Object.defineProperty(window, 'location', { configurable: true, value: realLocation });
});

async function openAndConfirm(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole('button', { name: 'Delete Account' }));
  const dialog = screen.getByRole('dialog');
  const confirm = within(dialog).getByRole('button', { name: 'Delete Account' });
  expect(confirm).toBeDisabled();
  await user.type(within(dialog).getByPlaceholderText('Type DELETE'), DELETE_CONFIRM_TEXT);
  expect(confirm).toBeEnabled();
  return { dialog, confirm };
}

describe('DangerZone', () => {
  it('deletes only after the typed confirmation, then reloads home with no way to resubmit', async () => {
    deleteAccount.mockResolvedValue({ success: true });
    const user = userEvent.setup();
    render(<DangerZone />);

    const { confirm } = await openAndConfirm(user);
    await user.click(confirm);

    expect(deleteAccount).toHaveBeenCalledOnce();
    expect(replace).toHaveBeenCalledWith('/');
    expect(confirm).toBeDisabled();
  });

  it('keeps the dialog open while the request is in flight', async () => {
    let settle: (value: { success: boolean }) => void = () => {};
    deleteAccount.mockReturnValue(new Promise((resolve) => (settle = resolve)));
    const user = userEvent.setup();
    render(<DangerZone />);

    const { dialog, confirm } = await openAndConfirm(user);
    await user.click(confirm);
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    await user.keyboard('{Escape}');

    expect(screen.getByRole('dialog')).toBeInTheDocument();
    settle({ success: true });
  });

  it('resets the typed confirmation when cancelled', async () => {
    const user = userEvent.setup();
    render(<DangerZone />);

    const { dialog } = await openAndConfirm(user);
    await user.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    await user.click(screen.getByRole('button', { name: 'Delete Account' }));

    expect(screen.getByPlaceholderText('Type DELETE')).toHaveValue('');
  });

  it('announces the error and stays on the page when deletion fails', async () => {
    deleteAccount.mockResolvedValue({ success: false, error: 'Backend unavailable' });
    const user = userEvent.setup();
    render(<DangerZone />);

    const { confirm } = await openAndConfirm(user);
    await user.click(confirm);

    expect(await screen.findByRole('alert')).toHaveTextContent('Backend unavailable');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(replace).not.toHaveBeenCalled();
  });

  it('recovers when the request itself fails', async () => {
    deleteAccount.mockRejectedValue(new Error('network down'));
    const user = userEvent.setup();
    render(<DangerZone />);

    const { confirm } = await openAndConfirm(user);
    await user.click(confirm);

    expect(await screen.findByRole('alert')).toHaveTextContent('Failed to delete account');
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(replace).not.toHaveBeenCalled();
  });
});
