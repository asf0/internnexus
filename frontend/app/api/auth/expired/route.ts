import { NextResponse } from 'next/server';
import { signOut } from '@/auth';
import { requestBackend } from '@/lib/api.server';
import { getBackendToken } from '@/lib/auth.server';
import { BASE_URL } from '@/lib/config';
import { safeReturnPath } from '@/lib/session-expired';

/**
 * Clears an Auth.js session whose backend token the backend no longer accepts,
 * then returns the visitor to the page they were on. With the cookie gone that
 * page treats them as signed out, so this cannot redirect-loop.
 *
 * It is a plain GET (server pages reach it via redirect()), so any site could
 * link to it. To keep that from signing people out, a session the backend
 * positively accepts is kept. Anything else clears it: no usable token, a 401,
 * or an inconclusive check (5xx, network error). Keeping the session on an
 * inconclusive check would let a page that just got a 401 redirect straight
 * back here in a loop while the backend is flaky.
 */
export async function GET(request: Request) {
  const next = safeReturnPath(new URL(request.url).searchParams.get('next'));
  if (await sessionIsRejected()) {
    await signOut({ redirect: false });
  }
  return NextResponse.redirect(new URL(next, BASE_URL));
}

async function sessionIsRejected(): Promise<boolean> {
  const token = await getBackendToken();
  if (!token.ok) return true;
  try {
    const result = await requestBackend('/users/me', {}, undefined, { auth: 'required' });
    return Boolean(result.failure);
  } catch {
    return true;
  }
}
