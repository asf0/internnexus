import { LOCAL_STORAGE_KEYS } from '@/lib/constants';

/** How long a dismissed sign-in prompt stays hidden. */
export const SIGNIN_PROMPT_SNOOZE_MS = 7 * 24 * 60 * 60 * 1000;

/** True unless the prompt was dismissed within the snooze window. Storage failures show it. */
export function shouldShowSignInPrompt(now = Date.now()): boolean {
  try {
    const dismissedAt = Number(localStorage.getItem(LOCAL_STORAGE_KEYS.SIGNIN_PROMPT_DISMISSED_AT));
    if (!Number.isFinite(dismissedAt) || dismissedAt <= 0) return true;
    const age = now - dismissedAt;
    return age < 0 || age > SIGNIN_PROMPT_SNOOZE_MS;
  } catch {
    return true;
  }
}

export function dismissSignInPrompt(now = Date.now()): void {
  try {
    localStorage.setItem(LOCAL_STORAGE_KEYS.SIGNIN_PROMPT_DISMISSED_AT, String(now));
  } catch {
    // Storage unavailable; the prompt may reappear, which is acceptable.
  }
}
