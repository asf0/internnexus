import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import type { UserProfile } from '@/lib/types/user';

const mocks = vi.hoisted(() => ({
  back: vi.fn(),
  refresh: vi.fn(),
  push: vi.fn(),
  updateSession: vi.fn(),
  updateUserProfile: vi.fn(),
  deleteAccount: vi.fn(),
  signOut: vi.fn(),
}));

vi.mock('next/navigation', () => ({
  useRouter: () => ({ back: mocks.back, refresh: mocks.refresh, push: mocks.push }),
}));

vi.mock('next-auth/react', () => ({
  useSession: () => ({ update: mocks.updateSession }),
  signOut: mocks.signOut,
}));

vi.mock('@/app/actions/user', () => ({
  updateUserProfile: mocks.updateUserProfile,
  deleteAccount: mocks.deleteAccount,
}));

import SettingsForm from '@/components/settings/SettingsForm';

const profile: UserProfile = {
  id: 'user-1',
  email: 'person@example.com',
  name: 'Existing Name',
  image: null,
  created_at: '2026-01-01T00:00:00Z',
  bio: null,
  phone: null,
  location: null,
  job_title: null,
  company: null,
  industry: null,
  skills: [],
  linkedin_url: null,
  portfolio_url: null,
  preferred_locations: [],
};

describe('SettingsForm', () => {
  beforeEach(() => {
    Object.values(mocks).forEach((mock) => mock.mockReset());
    mocks.updateUserProfile.mockResolvedValue({
      success: true,
      name: 'Updated Name',
      image: null,
    });
    mocks.updateSession.mockResolvedValue(undefined);
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it('enables saving only after a change and returns to a saved state', async () => {
    const user = userEvent.setup();
    render(<SettingsForm profile={profile} />);

    const saveButton = screen.getByRole('button', { name: /save all changes/i });
    expect(saveButton).toBeDisabled();
    expect(screen.getByText('All changes are saved.')).toBeInTheDocument();

    const nameInput = screen.getByLabelText('Full Name');
    await user.clear(nameInput);
    await user.type(nameInput, 'Updated Name');

    expect(saveButton).toBeEnabled();
    expect(screen.getByText('You have unsaved changes.')).toBeInTheDocument();

    await user.click(saveButton);

    await waitFor(() => expect(mocks.updateUserProfile).toHaveBeenCalledOnce());
    expect(mocks.updateUserProfile).toHaveBeenCalledWith(
      expect.objectContaining({ name: 'Updated Name' })
    );
    await waitFor(() => expect(saveButton).toBeDisabled());
    expect(screen.getByText('All changes are saved.')).toBeInTheDocument();
  });

  it('signs out and prompts to sign in again when the backend rejects the session', async () => {
    const user = userEvent.setup();
    mocks.updateUserProfile.mockResolvedValue({ success: false, unauthorized: true });
    render(<SettingsForm profile={profile} />);

    await user.type(screen.getByLabelText('Full Name'), ' X');
    await user.click(screen.getByRole('button', { name: /save all changes/i }));

    await waitFor(() =>
      expect(mocks.signOut).toHaveBeenCalledWith({ redirectTo: '/?auth=required' })
    );
  });

  it('recovers when the save request itself fails', async () => {
    const user = userEvent.setup();
    mocks.updateUserProfile.mockRejectedValue(new Error('network down'));
    render(<SettingsForm profile={profile} />);

    await user.type(screen.getByLabelText('Full Name'), ' X');
    await user.click(screen.getByRole('button', { name: /save all changes/i }));

    expect(await screen.findByText(/failed to save profile changes/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /save all changes/i })).toBeEnabled();
  });

  it('does not mark the form dirty on mount when persisted fields contain surrounding whitespace', () => {
    render(<SettingsForm profile={{ ...profile, name: ' Existing Name ', bio: '   ' }} />);

    expect(screen.getByRole('button', { name: /save all changes/i })).toBeDisabled();
    expect(screen.getByText('All changes are saved.')).toBeInTheDocument();
  });

  it('allows saving unrelated fields when legacy grandfathered phone or URL values are unchanged', async () => {
    const user = userEvent.setup();
    render(
      <SettingsForm
        profile={{
          ...profile,
          phone: '1'.repeat(500),
          linkedin_url: `https://linkedin.com/in/${'x'.repeat(2500)}`,
          portfolio_url: `https://example.com/${'y'.repeat(2500)}`,
        }}
      />
    );

    const nameInput = screen.getByLabelText('Full Name');
    await user.clear(nameInput);
    await user.type(nameInput, 'Updated Name');
    await user.click(screen.getByRole('button', { name: /save all changes/i }));

    await waitFor(() => expect(mocks.updateUserProfile).toHaveBeenCalledOnce());
    const submitted = mocks.updateUserProfile.mock.calls[0]?.[0] as Record<string, unknown>;
    expect(submitted.name).toBe('Updated Name');
    expect('phone' in submitted).toBe(false);
    expect('linkedin_url' in submitted).toBe(false);
    expect('portfolio_url' in submitted).toBe(false);
  });
});
