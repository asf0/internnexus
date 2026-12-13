import { SESSION_STORAGE_KEYS } from '@/lib/constants';

/** A pending apply older than this is treated as abandoned. */
export const PENDING_APPLY_MAX_AGE_MS = 10 * 60 * 1000;

export interface PendingApply {
  readonly url: string;
  readonly jobId: string | null;
}

export function clearPendingApplyStorage(): void {
  sessionStorage.removeItem(SESSION_STORAGE_KEYS.PENDING_APPLY_URL);
  sessionStorage.removeItem(SESSION_STORAGE_KEYS.PENDING_APPLY_JOB_ID);
  sessionStorage.removeItem(SESSION_STORAGE_KEYS.PENDING_APPLY_CREATED_AT);
}

export function storePendingApply(url: string, jobId: string, now = Date.now()): void {
  sessionStorage.setItem(SESSION_STORAGE_KEYS.PENDING_APPLY_URL, url);
  sessionStorage.setItem(SESSION_STORAGE_KEYS.PENDING_APPLY_JOB_ID, jobId);
  sessionStorage.setItem(SESSION_STORAGE_KEYS.PENDING_APPLY_CREATED_AT, String(now));
}

/**
 * Returns the stored pending apply, or null. Entries that are older than
 * PENDING_APPLY_MAX_AGE_MS, or that carry no valid timestamp, are cleared so
 * an abandoned attempt can never open a tab on a later sign-in.
 */
export function readPendingApply(now = Date.now()): PendingApply | null {
  const url = sessionStorage.getItem(SESSION_STORAGE_KEYS.PENDING_APPLY_URL);
  if (!url) return null;

  const createdAt = Number(sessionStorage.getItem(SESSION_STORAGE_KEYS.PENDING_APPLY_CREATED_AT));
  const age = now - createdAt;
  if (!Number.isFinite(createdAt) || createdAt <= 0 || age < 0 || age > PENDING_APPLY_MAX_AGE_MS) {
    clearPendingApplyStorage();
    return null;
  }

  return { url, jobId: sessionStorage.getItem(SESSION_STORAGE_KEYS.PENDING_APPLY_JOB_ID) };
}

/**
 * Opens a blank tab synchronously inside a user-activation handler so it is not
 * popup-blocked once we await tracking. Navigate it afterwards, and close it if
 * there is nothing to show. Returns null if the browser blocked it.
 */
export function openPlaceholderWindow(): Window | null {
  const placeholder = window.open('', '_blank');
  if (placeholder) {
    try {
      placeholder.opener = null;
    } catch {
      // Best effort; the apply target is an external site.
    }
  }
  return placeholder;
}
