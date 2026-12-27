import { beforeEach, describe, expect, it, vi } from 'vitest';

const auth = vi.hoisted(() => vi.fn());
const redirect = vi.hoisted(() =>
  vi.fn((url: string) => {
    throw new Error(`NEXT_REDIRECT ${url}`);
  })
);
vi.mock('@/auth', () => ({ auth }));
vi.mock('next/navigation', () => ({ redirect, notFound: vi.fn() }));
vi.mock('@/app/actions/user', () => ({
  fetchUserProfile: vi.fn(),
  fetchMCPApiKeys: vi.fn(),
  fetchUserResume: vi.fn(),
  fetchNotifications: vi.fn(),
  fetchSavedJobs: vi.fn(),
}));
vi.mock('@/components/settings', () => ({ SettingsForm: () => null }));
vi.mock('@/components/profile/ProfileExtras', () => ({ default: () => null }));

import ProfilePage from '@/app/(public)/profile/page';
import SettingsPage from '@/app/(public)/settings/page';

describe('account pages for signed-out visitors', () => {
  beforeEach(() => {
    auth.mockResolvedValue(null);
    redirect.mockClear();
  });

  it.each([
    ['settings', SettingsPage, '/?auth=required&callbackUrl=%2Fsettings'],
    ['profile', ProfilePage, '/?auth=required&callbackUrl=%2Fprofile'],
  ])('sends /%s to the sign-in prompt and back', async (_name, Page, target) => {
    await expect(Page()).rejects.toThrow('NEXT_REDIRECT');
    expect(redirect).toHaveBeenCalledWith(target);
  });
});
