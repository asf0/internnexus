import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import UserMenu from '@/components/common/UserMenu';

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
});
