'use client';

import { useCallback, useRef, useState } from 'react';
import { trackJobClick } from '@/app/actions/jobs';
import { openPlaceholderWindow, withUtmSource } from '@/lib/apply-window';
import { dismissSignInPrompt, shouldShowSignInPrompt } from '@/lib/signin-prompt';
import { toSafeHttpUrl } from '@/lib/utils';

export interface ApplyToast {
  readonly type: 'error' | 'warning';
  readonly message: string;
}

interface UseJobApplyOptions {
  readonly isAuthenticated: boolean;
  /** Set false while the session state is unknown; defaults to true. */
  readonly allowSignInPrompt?: boolean;
  readonly onToast: (toast: ApplyToast) => void;
  readonly onAuthenticatedOpened?: (jobId: string) => void;
}

const INVALID_URL_TOAST: ApplyToast = {
  type: 'error',
  message: 'This apply link is invalid or unsupported.',
};

const POPUP_BLOCKED_TOAST: ApplyToast = {
  type: 'warning',
  message: 'Popup blocked. Please allow popups for this site, then try Apply again.',
};

/**
 * Shared apply-link opener, click-tracking, popup-block fallback, and
 * anonymous sign-in prompt flow used by both `ApplyNowAuthButton` and
 * `useJobActions`.
 */
export function useJobApply({
  isAuthenticated,
  allowSignInPrompt = true,
  onToast,
  onAuthenticatedOpened,
}: UseJobApplyOptions) {
  const [isSignInPromptOpen, setIsSignInPromptOpen] = useState(false);
  const [isApplying, setIsApplying] = useState(false);
  const isApplyingRef = useRef(false);

  const openApplyUrl = useCallback(
    (url: string, targetWindow?: Window | null) => {
      const safeUrl = toSafeHttpUrl(url);
      if (!safeUrl) {
        onToast(INVALID_URL_TOAST);
        if (targetWindow && !targetWindow.closed) targetWindow.close();
        return false;
      }

      if (targetWindow && !targetWindow.closed) {
        targetWindow.location.href = safeUrl;
        return true;
      }

      // No usable placeholder tab: the browser blocked the popup. Do not retry
      // with window.open(..., 'noopener'), which always returns null.
      onToast(POPUP_BLOCKED_TOAST);
      return false;
    },
    [onToast]
  );

  const applyToJob = useCallback(
    async (jobId: string, applyUrl: string) => {
      if (!isAuthenticated) {
        // Anonymous visitors go straight to the employer; sign-in is only
        // offered afterwards and never blocks the apply.
        // Placeholder first: window.open with noopener always returns null,
        // which would be misread as a blocked popup.
        if (!toSafeHttpUrl(applyUrl)) {
          onToast(INVALID_URL_TOAST);
          return;
        }
        if (!openApplyUrl(withUtmSource(applyUrl), openPlaceholderWindow())) return;
        // Fire-and-forget: the backend accepts anonymous clicks.
        trackJobClick(jobId).catch(() => {});
        if (allowSignInPrompt && shouldShowSignInPrompt()) setIsSignInPromptOpen(true);
        return;
      }

      if (isApplyingRef.current) return;
      isApplyingRef.current = true;
      setIsApplying(true);
      // Open the tab synchronously: awaiting the tracking call first would lose
      // the user activation and get the popup blocked (notably in Safari).
      const applyWindow = openPlaceholderWindow();
      let targetUrl = applyUrl;
      try {
        const result = await trackJobClick(jobId);
        if (!('error' in result)) targetUrl = result.apply_url;
      } catch {
        // Tracking must never block the apply; use the original URL.
      } finally {
        isApplyingRef.current = false;
        setIsApplying(false);
      }
      if (openApplyUrl(targetUrl, applyWindow)) {
        onAuthenticatedOpened?.(jobId);
      }
    },
    [isAuthenticated, allowSignInPrompt, onToast, openApplyUrl, onAuthenticatedOpened]
  );

  const dismissPrompt = useCallback(() => {
    dismissSignInPrompt();
    setIsSignInPromptOpen(false);
  }, []);

  return {
    isApplying,
    isSignInPromptOpen,
    dismissSignInPrompt: dismissPrompt,
    applyToJob,
  };
}
