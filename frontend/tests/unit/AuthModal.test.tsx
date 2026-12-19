import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import AuthModal from '@/components/auth/AuthModal';

vi.mock('next-auth/react', () => ({
  getProviders: vi.fn(async () => ({ github: {}, google: {} })),
  signIn: vi.fn(),
}));

afterEach(cleanup);

describe('AuthModal', () => {
  it('shows the message it was opened with', async () => {
    render(
      <AuthModal isOpen onClose={vi.fn()} initialError="This account has been deactivated." />
    );

    expect(screen.getByText('This account has been deactivated.')).toBeInTheDocument();
    await waitFor(() => expect(screen.getAllByRole('button').length).toBeGreaterThan(1));
  });

  it('shows no error by default', () => {
    render(<AuthModal isOpen onClose={vi.fn()} />);

    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });
});
