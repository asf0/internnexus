import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import type { UserProfile } from '@/lib/types';

vi.mock('@/auth', () => ({
  auth: vi.fn(async () => ({ user: { id: 'u1', email: 'user@example.com' } })),
}));
vi.mock('@/app/actions/user', () => ({
  fetchUserProfile: vi.fn(),
  fetchUserResume: vi.fn(async () => ({ data: null })),
  fetchNotifications: vi.fn(async () => []),
  fetchSavedJobs: vi.fn(async () => []),
}));
vi.mock('@/components/profile/ProfileExtras', () => ({
  default: () => <div data-testid="profile-extras" />,
}));
vi.mock('@/components/settings/DangerZone', () => ({
  DangerZone: () => <div data-testid="danger-zone" />,
}));

import { fetchUserProfile } from '@/app/actions/user';
import ProfilePage from '@/app/(public)/profile/page';

const baseProfile: UserProfile = {
  id: 'u1',
  email: 'user@example.com',
  name: 'Alex',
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

afterEach(cleanup);

describe('ProfilePage optional sections and empty state', () => {
  it('omits the Professional Information card and shows the empty state when all optional fields are empty', async () => {
    vi.mocked(fetchUserProfile).mockResolvedValueOnce(baseProfile);

    render(await ProfilePage());

    expect(screen.queryByText('Professional Information')).not.toBeInTheDocument();
    expect(screen.getByText('No additional profile information yet.')).toBeInTheDocument();
  });

  it('shows Professional Information and hides the empty state when only phone is set', async () => {
    vi.mocked(fetchUserProfile).mockResolvedValueOnce({
      ...baseProfile,
      phone: '+1 555-0100',
    });

    render(await ProfilePage());

    expect(screen.getByText('Professional Information')).toBeInTheDocument();
    expect(screen.getByText('+1 555-0100')).toBeInTheDocument();
    expect(screen.queryByText('No additional profile information yet.')).not.toBeInTheDocument();
  });

  it('shows Professional Information and hides the empty state when only preferred_locations is set', async () => {
    vi.mocked(fetchUserProfile).mockResolvedValueOnce({
      ...baseProfile,
      preferred_locations: ['Remote'],
    });

    render(await ProfilePage());

    expect(screen.getByText('Professional Information')).toBeInTheDocument();
    expect(screen.getByText('Remote')).toBeInTheDocument();
    expect(screen.queryByText('No additional profile information yet.')).not.toBeInTheDocument();
  });
});
