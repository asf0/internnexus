import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const router = vi.hoisted(() => ({ refresh: vi.fn(), push: vi.fn(), replace: vi.fn() }));
vi.mock('next/navigation', () => ({ useRouter: () => router }));

const actions = vi.hoisted(() => ({
  createJob: vi.fn(),
  updateJob: vi.fn(),
  deactivateJob: vi.fn(),
  hardDeleteJob: vi.fn(),
  fetchUser: vi.fn(),
  grantAdmin: vi.fn(),
  revokeAdmin: vi.fn(),
  deactivateUser: vi.fn(),
  reactivateUser: vi.fn(),
  getUserClicks: vi.fn(),
  updateUserNotes: vi.fn(),
  deleteUser: vi.fn(),
}));
vi.mock('@/app/actions/admin', () => actions);

import { AdminToastProvider } from '@/components/admin/ui';
import CreateJobModal from '@/components/admin/CreateJobModal';
import JobDetailClient from '@/app/admin/jobs/[id]/JobDetailClient';
import UserDetailClient from '@/app/admin/users/[id]/UserDetailClient';

const click = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }));
/** Presses the button of the same name inside the confirmation dialog. */
const confirm = (name: string) =>
  fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name }));

// The server action rejects (connection lost, deploy in progress) instead of
// returning { error }: every control must become usable again and say so.
beforeEach(() => {
  for (const action of Object.values(actions)) {
    action.mockReset().mockRejectedValue(new Error('network down'));
  }
});
afterEach(cleanup);

describe('CreateJobModal', () => {
  it('stays open with an error and can be submitted again', async () => {
    render(<CreateJobModal isOpen onClose={vi.fn()} onSuccess={vi.fn()} />);
    const fill = (label: RegExp, value: string) =>
      fireEvent.change(screen.getByLabelText(label), { target: { value } });
    fill(/Job Title/, 'Intern');
    fill(/Company/, 'Acme');
    fill(/Location/, 'Remote');
    fill(/Apply/, 'https://example.com');
    fill(/Description/, 'Text');
    click(/Create Job/);

    expect(await screen.findByText(/Failed to create job/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Create Job/ })).toBeEnabled();
  });
});

describe('JobDetailClient', () => {
  const job = { id: 'j', title: 'Intern', company: 'Acme', location: 'Remote', apply_url: '' };
  const show = (is_active: boolean) =>
    render(
      <AdminToastProvider>
        <JobDetailClient jobId="j" initialJob={{ ...job, is_active } as never} />
      </AdminToastProvider>
    );

  it('recovers from a failed save', async () => {
    show(true);
    fireEvent.change(screen.getByLabelText(/Title/), { target: { value: 'New' } });
    click('Save changes');
    expect(await screen.findByText(/Failed to save changes/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Save changes' })).toBeEnabled();
  });

  it('recovers from a failed deactivation', async () => {
    show(true);
    click('Deactivate');
    confirm('Deactivate');
    expect(await screen.findByText(/Failed to deactivate job/)).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(screen.getByRole('button', { name: 'Deactivate' })).toBeEnabled();
  });

  it('recovers from a failed reactivation', async () => {
    show(false);
    click('Reactivate');
    expect(await screen.findByText(/Failed to reactivate job/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Reactivate' })).toBeEnabled();
  });

  it('recovers from a failed permanent deletion', async () => {
    show(false);
    click('Delete permanently');
    confirm('Delete permanently');
    expect(await screen.findByText(/Failed to delete job/)).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(screen.getByRole('button', { name: 'Delete permanently' })).toBeEnabled();
    expect(router.replace).not.toHaveBeenCalled();
  });

  it('labels created_at as Last seen and describes admin_hidden_at accurately on deactivate', () => {
    show(true);
    expect(screen.getByText('Last seen')).toBeInTheDocument();
    expect(screen.queryByText('First seen')).not.toBeInTheDocument();

    click('Deactivate');
    expect(
      screen.getByText(/will not reactivate it until an admin reactivates it/i)
    ).toBeInTheDocument();
  });

  it('renders a retryable load error instead of a 404 when loadError is provided', () => {
    render(
      <AdminToastProvider>
        <JobDetailClient jobId="j" initialJob={null} loadError="Backend unavailable" />
      </AdminToastProvider>
    );
    expect(screen.getByText('Unable to load job')).toBeInTheDocument();
    expect(screen.getByText('Backend unavailable')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
    expect(screen.queryByText('Job not found')).not.toBeInTheDocument();
  });
});

describe('UserDetailClient', () => {
  const show = (user: object = {}) => {
    render(
      <AdminToastProvider>
        <UserDetailClient
          userId="u"
          initialUser={{ id: 'u', email: 'u@example.test', is_active: true, ...user } as never}
          currentAdmin={{ id: 'me', role: 'super_admin' } as never}
        />
      </AdminToastProvider>
    );
    fireEvent.click(screen.getByRole('tab', { name: /Admin Actions/ }));
  };

  it.each([
    ['granting admin', {}, 'Grant Admin', 'Grant Access'],
    ['revoking admin', { is_admin: true, admin_role: 'admin' }, 'Revoke Admin', 'Revoke Access'],
    ['deactivating', {}, 'Deactivate', 'Deactivate'],
    ['reactivating', { is_active: false }, 'Reactivate', 'Reactivate'],
  ])('recovers from a failure while %s', async (_name, user, trigger, submit) => {
    show(user);
    click(trigger);
    confirm(submit);

    const dialog = screen.getByRole('dialog');
    expect(await within(dialog).findByText(/An error occurred/)).toBeInTheDocument();
    expect(within(dialog).getByRole('button', { name: submit })).toBeEnabled();
  });

  it('reports a change that worked even if reloading the user fails', async () => {
    actions.deactivateUser.mockResolvedValue({ success: true });
    show();
    click('Deactivate');
    confirm('Deactivate');

    expect(await screen.findByText('User deactivated successfully')).toBeInTheDocument();
    await waitFor(() => expect(actions.fetchUser).toHaveBeenCalled());
    expect(screen.queryByText(/An error occurred/)).toBeNull();
    // The next dialog must not open with a spinner instead of its button.
    click('Deactivate');
    expect(
      await within(screen.getByRole('dialog')).findByRole('button', { name: 'Deactivate' })
    ).toBeEnabled();
  });

  it('recovers from a failure to save notes', async () => {
    show();
    click('Save Notes');
    expect(await screen.findByText(/Failed to save notes/)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Save Notes' })).toBeEnabled();
  });

  it('recovers from a failed deletion', async () => {
    show();
    click('Delete User');
    fireEvent.click(within(screen.getByRole('dialog')).getAllByRole('button').at(-1)!);
    expect(await screen.findByText(/Failed to delete user/)).toBeInTheDocument();
    expect(router.replace).not.toHaveBeenCalled();
  });

  it('stops the click history spinner', async () => {
    show();
    fireEvent.click(screen.getByRole('tab', { name: /Click History/ }));
    expect(await screen.findByText(/Failed to load/)).toBeInTheDocument();
  });

  it('surfaces error responses returned when loading click history and preserves page on failure', async () => {
    actions.getUserClicks
      .mockResolvedValueOnce({
        data: {
          items: [
            {
              id: 'c1',
              job_id: 'j1',
              job_title: 'Intern',
              company: 'Acme',
              apply_url: null,
              clicked_at: '2026-12-01T00:00:00Z',
              utm_source: 'site',
              utm_medium: null,
              utm_campaign: null,
            },
          ],
          total: 25,
          page: 1,
          page_size: 10,
          total_pages: 3,
        },
      })
      .mockResolvedValueOnce({ error: 'Failed to fetch user clicks' });

    show();
    fireEvent.click(screen.getByRole('tab', { name: /Click History/ }));
    expect(await screen.findByText('Page 1 of 3')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Next' }));
    expect(await screen.findByText('Failed to fetch user clicks')).toBeInTheDocument();
    // Pagination indicator must stay on page 1 after page 2 fails to load.
    expect(screen.getByText('Page 1 of 3')).toBeInTheDocument();
  });

  it('renders a retryable load error instead of a 404 when loadError is provided', () => {
    render(
      <AdminToastProvider>
        <UserDetailClient
          userId="u"
          initialUser={null}
          currentAdmin={null}
          loadError="Not authenticated"
        />
      </AdminToastProvider>
    );
    expect(screen.getByText('Unable to load user')).toBeInTheDocument();
    expect(screen.getByText('Not authenticated')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument();
    expect(screen.queryByText('User Not Found')).not.toBeInTheDocument();
  });
});
