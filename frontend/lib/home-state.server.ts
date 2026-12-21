import 'server-only';
import { cache } from 'react';
import { redirect } from 'next/navigation';
import { BackendError, backendFetch } from '@/lib/api.server';
import { HomeStateSchema, UnreadCountResponseSchema } from '@/lib/schemas';
import { sessionExpiredUrl } from '@/lib/session-expired';
import type { HomeState } from '@/lib/types/user';

const EMPTY_HOME_STATE: HomeState = { unread_count: 0, saved_job_ids: [], applied_job_ids: [] };

/**
 * Homepage bootstrap for a signed-in user: unread count, saved ids and applied
 * ids in one request. A revoked backend session (401) clears the stale
 * sign-in instead of showing it, then opens `returnTo`.
 */
export const loadHomeState = cache(async (returnTo = '/'): Promise<HomeState> => {
  try {
    return await backendFetch('/users/me/home-state', { cache: 'no-store' }, HomeStateSchema);
  } catch (error) {
    if (error instanceof BackendError && error.status === 401) {
      redirect(sessionExpiredUrl(returnTo));
    }
    return EMPTY_HOME_STATE;
  }
});

/**
 * Unread badge for the site header on every public page. It uses the small
 * unread-count endpoint and never redirects: a visitor who lands on a job page
 * must stay there; the home page handles an expired session.
 */
export const loadUnreadCount = cache(async (): Promise<number> => {
  try {
    const data = await backendFetch(
      '/users/me/notifications/unread-count',
      { cache: 'no-store' },
      UnreadCountResponseSchema
    );
    return data.unread_count || 0;
  } catch {
    return 0;
  }
});
