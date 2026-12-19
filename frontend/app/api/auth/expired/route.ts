import { NextResponse } from 'next/server';
import { signOut } from '@/auth';
import { BackendError, requestBackend } from '@/lib/api.server';
import { getBackendToken } from '@/lib/auth.server';
import { BASE_URL } from '@/lib/config';
import { safeReturnPath } from '@/lib/session-expired';

/**
 * Clears an Auth.js session whose backend token the backend no longer accepts,
 * then returns the visitor to the page they were on. With the cookie gone that
 * page treats them as signed out, so this cannot redirect-loop.
 *
 * It is a plain GET (server pages reach it via redirect()), so any site could
 * link to it. To keep that from signing people out, the session is cleared
 * only on a positive rejection: no usable token, or the backend answering 401
 * or 403 to the token. A session the backend accepts is kept, and so is one
 * the backend merely failed to answer for (429, 5xx, network error): a backend
 * blip must not sign everybody out.
 *
 * Loop guard. The caller got its 401 from the backend, so an inconclusive
 * check here normally clears up on its own. But if it does not (say /users/me
 * stays rate-limited while the page's endpoint keeps answering 401), keeping
 * the session would bounce page -> here -> page forever. So the first
 * inconclusive pass keeps the session and sets a short-lived cookie; a second
 * inconclusive pass within that window, which only happens if the page sent
 * the visitor straight back, signs out. That bounds the loop to one extra
 * round trip.
 */
const INCONCLUSIVE_COOKIE = 'inx_session_check';
const INCONCLUSIVE_WINDOW_SECONDS = 30;

type SessionCheck = 'rejected' | 'accepted' | 'inconclusive';

export async function GET(request: Request) {
  const next = safeReturnPath(new URL(request.url).searchParams.get('next'));
  const check = await checkSession();
  const alreadyRetried = hasCookie(request, INCONCLUSIVE_COOKIE);

  const clear = check === 'rejected' || (check === 'inconclusive' && alreadyRetried);
  if (clear) {
    await signOut({ redirect: false });
  }

  const response = NextResponse.redirect(new URL(next, BASE_URL));
  if (check === 'inconclusive' && !alreadyRetried) {
    response.cookies.set(INCONCLUSIVE_COOKIE, '1', {
      path: '/api/auth/expired',
      httpOnly: true,
      sameSite: 'lax',
      secure: BASE_URL.startsWith('https://'),
      maxAge: INCONCLUSIVE_WINDOW_SECONDS,
    });
  } else if (check !== 'inconclusive' || clear) {
    response.cookies.delete({ name: INCONCLUSIVE_COOKIE, path: '/api/auth/expired' });
  }
  return response;
}

function isRejection(status: number): boolean {
  return status === 401 || status === 403;
}

async function checkSession(): Promise<SessionCheck> {
  const token = await getBackendToken();
  if (!token.ok) return 'rejected';
  try {
    const result = await requestBackend('/users/me', {}, undefined, { auth: 'required' });
    if (!result.failure) return 'accepted';
    return isRejection(result.failure.status) ? 'rejected' : 'inconclusive';
  } catch (error) {
    if (error instanceof BackendError && isRejection(error.status)) return 'rejected';
    return 'inconclusive';
  }
}

function hasCookie(request: Request, name: string): boolean {
  const header = request.headers.get('cookie') ?? '';
  return header.split(';').some((part) => part.trim().startsWith(`${name}=`));
}
