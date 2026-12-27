import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import UserMenu from '@/components/common/UserMenu';
import { logoutUser } from '@/app/actions/auth';

const query = vi.hoisted(() => ({ current: '' }));
const authModal = vi.hoisted(() => vi.fn());
vi.mock('next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), refresh: vi.fn() }),
  useSearchParams: () => new URLSearchParams(query.current),
}));
vi.mock('next/dynamic', () => ({
  default: () => (props: { callbackUrl?: string }) => {
    authModal(props);
    return <div role="dialog">auth modal</div>;
  },
}));
vi.mock('@/app/actions/auth', () => ({ logoutUser: vi.fn() }));

afterEach(() => {
  cleanup();
  authModal.mockReset();
  query.current = '';
});

describe('UserMenu', () => {
  it('opens sign-in by itself when a protected page redirected here', () => {
    query.current = 'auth=required&callbackUrl=%2Fprofile';
    render(<UserMenu user={null} />);

    expect(screen.getByRole('dialog')).toBeInTheDocument();
    expect(authModal).toHaveBeenLastCalledWith(
      expect.objectContaining({ callbackUrl: '/profile' })
    );
  });

  it('opens sign-in with the refusal message after a refused sign-in', () => {
    query.current = 'auth=error&reason=account_exists_other_provider';
    render(<UserMenu user={null} />);

    expect(screen.getByRole('dialog')).toBeInTheDocument();
    expect(authModal).toHaveBeenLastCalledWith(
      expect.objectContaining({
        initialError:
          'An account with this email already exists. Sign in with the provider you used originally.',
      })
    );
  });

  it('shows the deactivated-account message', () => {
    query.current = 'auth=error&reason=account_deactivated';
    render(<UserMenu user={null} />);

    expect(authModal).toHaveBeenLastCalledWith(
      expect.objectContaining({ initialError: 'This account has been deactivated.' })
    );
  });

  it('never shows text taken from the URL', () => {
    query.current = 'auth=error&reason=%3Cb%3Eevil%3C%2Fb%3E';
    render(<UserMenu user={null} />);

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });

  it('ignores an unsafe callbackUrl', () => {
    query.current = 'auth=required&callbackUrl=https%3A%2F%2Fevil.example';
    render(<UserMenu user={null} />);

    expect(authModal).toHaveBeenLastCalledWith(expect.objectContaining({ callbackUrl: undefined }));
  });

  it('stays closed without the auth param', () => {
    render(<UserMenu user={null} />);

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Sign in' })).toBeInTheDocument();
  });

  it('names the account button after the visible user name', () => {
    render(<UserMenu user={{ name: 'Alex Rivera', email: 'alex@example.test' }} />);

    expect(screen.getByRole('button', { name: 'Alex Rivera, account menu' })).toBeInTheDocument();
  });

  it('catches rejected logoutUser calls and surfaces an error alert', async () => {
    const user = userEvent.setup();
    vi.mocked(logoutUser).mockRejectedValueOnce(new Error('Network down'));

    render(<UserMenu user={{ name: 'Alex Rivera', email: 'alex@example.test' }} />);

    await user.click(screen.getByRole('button', { name: 'Alex Rivera, account menu' }));
    await user.click(screen.getByRole('menuitem', { name: 'Sign out' }));

    expect(await screen.findByRole('alert')).toHaveTextContent(
      'Failed to sign out. Please try again.'
    );
  });

  it('renders a non-focusable backdrop above z-50 so it is not a keyboard tab stop', async () => {
    const user = userEvent.setup();
    const { container } = render(
      <UserMenu user={{ name: 'Alex Rivera', email: 'alex@example.test' }} />
    );

    const trigger = screen.getByRole('button', { name: 'Alex Rivera, account menu' });
    await user.click(trigger);

    const backdrop = container.querySelector('button[aria-hidden="true"]');
    expect(backdrop).not.toBeNull();
    expect(backdrop).toHaveAttribute('tabindex', '-1');
    expect(backdrop?.className).toContain('z-[59]');

    await user.tab();
    expect(screen.getByRole('menuitem', { name: 'My Profile' })).toHaveFocus();
  });
});
