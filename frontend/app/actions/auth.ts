'use server';

import { requestBackend } from '@/lib/api.server';

export type LogoutResult = { success: true } | { success: false; error: string };

/**
 * Backend revocation is best-effort: if the backend is down, rate-limiting or
 * rejects the token, the local session is still cleared. Otherwise a user
 * could never sign out during an outage, and the token would stay usable
 * until it expires on its own.
 */
export async function logoutUser(): Promise<LogoutResult> {
  try {
    const result = await requestBackend('/auth/logout', { method: 'POST' });
    if (result.failure && result.failure.status !== 401 && process.env.NODE_ENV !== 'production') {
      console.error('Backend logout failed:', result.failure.status, result.failure.message);
    }
  } catch (error) {
    if (process.env.NODE_ENV !== 'production') {
      console.error('Backend logout error:', error);
    }
  }

  try {
    const { signOut } = await import('@/auth');
    await signOut({ redirect: false });
  } catch (error) {
    if (process.env.NODE_ENV !== 'production') {
      console.error('Sign-out error:', error);
    }
    return { success: false, error: 'Failed to sign out. Please try again.' };
  }
  return { success: true };
}
