import { cookies } from 'next/headers';
import { cache } from 'react';
import { readBackendToken, type BackendTokenResult } from './backend-token';

export type { BackendTokenResult } from './backend-token';

/**
 * Server-side only helper to get the backend JWT token.
 * This token is NEVER exposed to the client - it stays in the HTTP-only cookie.
 * Use this in server actions and API routes to make authenticated requests to the backend.
 */
export const getBackendToken = cache(async function getBackendToken(): Promise<BackendTokenResult> {
  const authSecret = process.env.AUTH_SECRET;
  if (!authSecret) {
    if (process.env.NEXT_PHASE === 'phase-production-build') {
      return { ok: false, reason: 'missing' };
    }
    throw new Error('AUTH_SECRET environment variable is required');
  }

  const cookieStore = await cookies();
  return readBackendToken((name) => cookieStore.get(name)?.value, authSecret);
});
