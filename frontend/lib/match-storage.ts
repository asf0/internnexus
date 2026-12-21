import { LOCAL_STORAGE_KEYS, SESSION_STORAGE_KEYS } from '@/lib/constants';

export const MATCH_STATE_UPDATED_EVENT = 'internnexus:match-state-updated';

interface StoredMatch {
  readonly sessionId: string | null;
  readonly scores: Record<string, number>;
}

/** Holds the match for this page view when the browser blocks storage. */
let unsavedMatch: StoredMatch | null = null;

function parseScores(raw: string | null): Record<string, number> {
  const parsed: unknown = raw ? JSON.parse(raw) : null;
  return parsed && typeof parsed === 'object' ? (parsed as Record<string, number>) : {};
}

function attempt<T>(access: () => T, fallback: T): T {
  try {
    return access();
  } catch {
    return fallback;
  }
}

export function readStoredMatch(): StoredMatch {
  if (unsavedMatch) return unsavedMatch;
  return {
    sessionId: attempt(() => sessionStorage.getItem(SESSION_STORAGE_KEYS.MATCH_SESSION), null),
    scores: attempt(() => parseScores(localStorage.getItem(LOCAL_STORAGE_KEYS.MATCH_SCORES)), {}),
  };
}

export function storeMatch(sessionId: string, scores: Record<string, number>): void {
  try {
    localStorage.setItem(LOCAL_STORAGE_KEYS.MATCH_SCORES, JSON.stringify(scores));
    sessionStorage.setItem(SESSION_STORAGE_KEYS.MATCH_SESSION, sessionId);
    unsavedMatch = null;
  } catch {
    unsavedMatch = { sessionId, scores };
  }
  window.dispatchEvent(new Event(MATCH_STATE_UPDATED_EVENT));
}

export function clearStoredMatch(): void {
  unsavedMatch = null;
  attempt(() => localStorage.removeItem(LOCAL_STORAGE_KEYS.MATCH_SCORES), undefined);
  attempt(() => sessionStorage.removeItem(SESSION_STORAGE_KEYS.MATCH_SESSION), undefined);
  window.dispatchEvent(new Event(MATCH_STATE_UPDATED_EVENT));
}
