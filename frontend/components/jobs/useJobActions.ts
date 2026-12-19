'use client';

import { useState, useEffect, useCallback } from 'react';
import { markApplied, saveJob, unmarkApplied, unsaveJob } from '@/app/actions/user';
import { trackJobClick } from '@/app/actions/jobs';
import { openPlaceholderWindow, withUtmSource } from '@/lib/apply-window';
import { dismissSignInPrompt, shouldShowSignInPrompt } from '@/lib/signin-prompt';
import { toSafeHttpUrl } from '@/lib/utils';

interface UseJobActionsProps {
  readonly isAuthenticated: boolean;
  readonly initialSavedJobIds: string[];
  readonly initialAppliedJobIds: string[];
}

export interface JobActionToast {
  readonly message: string;
  readonly type: 'success' | 'error' | 'warning' | 'info';
}

export function useJobActions({
  isAuthenticated,
  initialSavedJobIds,
  initialAppliedJobIds,
}: UseJobActionsProps) {
  const [savedJobIds, setSavedJobIds] = useState<Set<string>>(new Set(initialSavedJobIds));
  const [appliedJobIds, setAppliedJobIds] = useState<Set<string>>(new Set(initialAppliedJobIds));

  // The server re-sends these after sign-in/out (router.refresh()); useState
  // only seeds once, so resync when the incoming props change.
  const savedKey = initialSavedJobIds.join('|');
  const appliedKey = initialAppliedJobIds.join('|');
  const [syncedKeys, setSyncedKeys] = useState({ savedKey, appliedKey });
  if (syncedKeys.savedKey !== savedKey || syncedKeys.appliedKey !== appliedKey) {
    setSyncedKeys({ savedKey, appliedKey });
    if (syncedKeys.savedKey !== savedKey) setSavedJobIds(new Set(initialSavedJobIds));
    if (syncedKeys.appliedKey !== appliedKey) setAppliedJobIds(new Set(initialAppliedJobIds));
  }

  const [isSignInPromptOpen, setIsSignInPromptOpen] = useState(false);
  const [actionToast, setActionToast] = useState<JobActionToast | null>(null);
  const [pendingSaveJobIds, setPendingSaveJobIds] = useState<Set<string>>(new Set());
  const [pendingAppliedJobIds, setPendingAppliedJobIds] = useState<Set<string>>(new Set());

  const [saveAuthModalOpen, setSaveAuthModalOpen] = useState(false);
  const [pendingSaveJobId, setPendingSaveJobId] = useState<string | null>(null);
  const [pendingSaveState, setPendingSaveState] = useState<boolean | null>(null);

  const [pendingAppliedConfirmJobId, setPendingAppliedConfirmJobId] = useState<string | null>(null);

  const setPendingForJob = useCallback(
    (
      setter: React.Dispatch<React.SetStateAction<Set<string>>>,
      jobId: string,
      isPending: boolean
    ) => {
      setter((current) => {
        const next = new Set(current);
        if (isPending) next.add(jobId);
        else next.delete(jobId);
        return next;
      });
    },
    []
  );

  const handleToggleSave = useCallback(
    async (jobId: string, shouldSave: boolean) => {
      if (!isAuthenticated) {
        setPendingSaveJobId(jobId);
        setPendingSaveState(shouldSave);
        setSaveAuthModalOpen(true);
        return;
      }

      setPendingForJob(setPendingSaveJobIds, jobId, true);
      try {
        const result = shouldSave ? await saveJob(jobId) : await unsaveJob(jobId);
        if (!result.success) {
          setActionToast({
            type: 'error',
            message: result.error || 'Unable to update this saved job. Please try again.',
          });
          return;
        }

        setSavedJobIds((prev) => {
          const next = new Set(prev);
          if (shouldSave) next.add(jobId);
          else next.delete(jobId);
          return next;
        });
        setActionToast({
          type: 'success',
          message: shouldSave ? 'Job saved.' : 'Job removed from saved jobs.',
        });
      } catch {
        setActionToast({
          type: 'error',
          message: 'Unable to update this saved job. Please try again.',
        });
      } finally {
        setPendingForJob(setPendingSaveJobIds, jobId, false);
      }
    },
    [isAuthenticated, setPendingForJob]
  );

  const handleToggleApplied = useCallback(
    async (jobId: string, shouldApply: boolean) => {
      if (!isAuthenticated) {
        setActionToast({
          type: 'info',
          message: 'Sign in to track your applications.',
        });
        return;
      }

      setPendingForJob(setPendingAppliedJobIds, jobId, true);
      try {
        const result = shouldApply ? await markApplied(jobId) : await unmarkApplied(jobId);
        if (!result.success) {
          setActionToast({
            type: 'error',
            message: result.error || 'Unable to update this application. Please try again.',
          });
          return;
        }
        setAppliedJobIds((prev) => {
          const next = new Set(prev);
          if (shouldApply) next.add(jobId);
          else next.delete(jobId);
          return next;
        });
        setActionToast({
          type: 'success',
          message: shouldApply ? 'Job marked as applied.' : 'Application marker removed.',
        });
      } catch {
        setActionToast({
          type: 'error',
          message: 'Unable to update this application. Please try again.',
        });
      } finally {
        setPendingForJob(setPendingAppliedJobIds, jobId, false);
      }
    },
    [isAuthenticated, setPendingForJob]
  );

  /**
   * "Yes, I applied" on the confirm prompt. The prompt is cleared afterwards
   * only if it still belongs to `jobId`: another job's prompt may have replaced
   * it while the request was in flight, and that one must stay. In-flight state
   * is the same pending set the card buttons use.
   */
  const confirmApplied = useCallback(
    async (jobId: string) => {
      await handleToggleApplied(jobId, true);
      setPendingAppliedConfirmJobId((current) => (current === jobId ? null : current));
    },
    [handleToggleApplied]
  );

  const promptAppliedConfirmation = useCallback((jobId: string) => {
    setPendingAppliedConfirmJobId(jobId);
  }, []);

  const openApplyUrl = useCallback((url: string, targetWindow?: Window | null) => {
    const safeUrl = toSafeHttpUrl(url);
    if (!safeUrl) {
      setActionToast({ type: 'error', message: 'This apply link is invalid or unsupported.' });
      if (targetWindow && !targetWindow.closed) targetWindow.close();
      return false;
    }

    if (targetWindow && !targetWindow.closed) {
      targetWindow.location.href = safeUrl;
      return true;
    }

    // No usable placeholder tab: the browser blocked the popup. Do not retry
    // with window.open(..., 'noopener'), which always returns null.
    setActionToast({
      type: 'warning',
      message: 'Popup blocked. Please allow popups for this site, then try Apply again.',
    });
    return false;
  }, []);

  const dismissSignInPromptNow = useCallback(() => {
    dismissSignInPrompt();
    setIsSignInPromptOpen(false);
  }, []);

  const handleApply = useCallback(
    async (jobId: string, applyUrl: string) => {
      if (!isAuthenticated) {
        // Anonymous visitors go straight to the employer; sign-in is only
        // offered afterwards. Tracking is fire-and-forget (the backend
        // accepts anonymous clicks).
        // Placeholder first: window.open with noopener always returns null,
        // which would be misread as a blocked popup.
        if (!toSafeHttpUrl(applyUrl)) {
          setActionToast({ type: 'error', message: 'This apply link is invalid or unsupported.' });
          return;
        }
        if (!openApplyUrl(withUtmSource(applyUrl), openPlaceholderWindow())) return;
        trackJobClick(jobId).catch(() => {});
        if (shouldShowSignInPrompt()) setIsSignInPromptOpen(true);
        return;
      }
      // Open the tab synchronously: awaiting the tracking call first would lose
      // the user activation and get the popup blocked (notably in Safari).
      const applyWindow = openPlaceholderWindow();
      let targetUrl = applyUrl;
      try {
        const result = await trackJobClick(jobId);
        if (!('error' in result)) targetUrl = result.apply_url;
      } catch {
        // Tracking must never block the apply; use the original URL.
      }
      if (openApplyUrl(targetUrl, applyWindow)) promptAppliedConfirmation(jobId);
    },
    [isAuthenticated, openApplyUrl, promptAppliedConfirmation]
  );

  useEffect(() => {
    if (!actionToast) return;
    const timeoutId = window.setTimeout(() => setActionToast(null), 5000);
    return () => window.clearTimeout(timeoutId);
  }, [actionToast]);

  return {
    savedJobIds,
    appliedJobIds,
    pendingSaveJobIds,
    pendingAppliedJobIds,
    isSignInPromptOpen,
    saveAuthModalOpen,
    actionToast,
    pendingAppliedConfirmJobId,
    pendingSaveJobId,
    pendingSaveState,
    setSavedJobIds,
    setAppliedJobIds,
    dismissSignInPrompt: dismissSignInPromptNow,
    setSaveAuthModalOpen,
    setPendingSaveJobId,
    setPendingSaveState,
    setActionToast,
    setPendingAppliedConfirmJobId,
    handleToggleSave,
    handleToggleApplied,
    confirmApplied,
    handleApply,
  };
}
