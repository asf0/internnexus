import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { getProviders } from 'next-auth/react';
import AuthModal from '@/components/auth/AuthModal';

vi.mock('next-auth/react', () => ({
  getProviders: vi.fn(),
  signIn: vi.fn(),
}));

const mockedGetProviders = vi.mocked(getProviders);

beforeEach(() => {
  mockedGetProviders.mockResolvedValue({ github: {}, google: {} } as never);
});

afterEach(cleanup);

describe('AuthModal', () => {
  it('shows the message it was opened with', async () => {
    render(
      <AuthModal isOpen onClose={vi.fn()} initialError="This account has been deactivated." />
    );

    expect(screen.getByText('This account has been deactivated.')).toBeInTheDocument();
    await waitFor(() => expect(screen.getAllByRole('button').length).toBeGreaterThan(1));
  });

  it('shows no error by default and renders valid phrasing content inside the heading', () => {
    render(<AuthModal isOpen onClose={vi.fn()} />);

    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
    const heading = screen.getByRole('heading', { level: 2 });
    expect(heading.querySelector('p')).toBeNull();
  });

  it('does not flash "No sign-in providers" while loading providers', () => {
    mockedGetProviders.mockReturnValue(new Promise(() => {}));

    render(<AuthModal isOpen onClose={vi.fn()} />);

    expect(screen.getByText(/Loading sign-in options/)).toBeInTheDocument();
    expect(
      screen.queryByText('No sign-in providers are currently configured.')
    ).not.toBeInTheDocument();
  });

  it('shows an error alert instead of unconfigured notice when loading providers fails', async () => {
    mockedGetProviders.mockRejectedValue(new Error('network down'));

    render(<AuthModal isOpen onClose={vi.fn()} />);

    expect(
      await screen.findByText('Unable to load sign-in providers. Please try again.')
    ).toBeInTheDocument();
    expect(
      screen.queryByText('No sign-in providers are currently configured.')
    ).not.toBeInTheDocument();
  });

  it('shows unconfigured notice only when providers load as empty', async () => {
    mockedGetProviders.mockResolvedValue({} as never);

    render(<AuthModal isOpen onClose={vi.fn()} />);

    expect(
      await screen.findByText('No sign-in providers are currently configured.')
    ).toBeInTheDocument();
  });
});
