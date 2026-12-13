import { BackendError, requestBackend } from './api.server';

export type AdminAccess = 'admin' | 'denied' | 'error';

/**
 * Verify if the current user has admin access by calling the admin endpoint.
 * Only 401/403 mean "not an admin"; network errors and 5xx are reported as
 * 'error' so a transient outage is not shown as a permissions problem.
 */
export async function verifyAdminAccess(): Promise<AdminAccess> {
  try {
    const result = await requestBackend('/admin/jobs');
    if (!result.failure) return 'admin';
    return result.failure.status === 401 || result.failure.status === 403 ? 'denied' : 'error';
  } catch (error) {
    if (error instanceof BackendError && error.status === 401) return 'denied';
    return 'error';
  }
}
