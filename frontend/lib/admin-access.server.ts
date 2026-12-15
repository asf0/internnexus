import { cache } from 'react';
import { BackendError, requestBackend } from './api.server';
import { CurrentAdminInfoSchema } from './schemas';

export type AdminAccess = 'admin' | 'denied' | 'error';

/**
 * GET /admin/me once per request: the admin layout's access check and pages
 * that need the admin's role (user detail) share the answer instead of each
 * spending a call against the endpoint's per-IP rate limit.
 */
const requestAdminMe = cache(() => requestBackend<unknown>('/admin/me'));

/**
 * Verify if the current user has admin access by asking the backend who they
 * are (GET /admin/me, a single lookup; not a data endpoint, which would run a
 * full query on every admin page load).
 * Only 401/403 mean "not an admin"; network errors and 5xx are reported as
 * 'error' so a transient outage is not shown as a permissions problem.
 */
export async function verifyAdminAccess(): Promise<AdminAccess> {
  try {
    const result = await requestAdminMe();
    if (!result.failure) return 'admin';
    return result.failure.status === 401 || result.failure.status === 403 ? 'denied' : 'error';
  } catch (error) {
    if (error instanceof BackendError && error.status === 401) return 'denied';
    return 'error';
  }
}

/** The signed-in admin's id and role, or null if unavailable. */
export async function getCurrentAdmin() {
  try {
    const result = await requestAdminMe();
    if (result.failure) return null;
    const parsed = CurrentAdminInfoSchema.safeParse(result.data);
    return parsed.success ? parsed.data : null;
  } catch {
    return null;
  }
}
