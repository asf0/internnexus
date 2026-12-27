'use client';

import { useState, useEffect, useCallback } from 'react';
import { markApplied, saveJob, unmarkApplied, unsaveJob } from '@/app/actions/user';
import { useJobApply } from './useJobApply';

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

  const [actionToast, setActionToast] = useState<JobActionToast | null>(null);
  const [pendingSaveJobIds, setPendingSaveJobIds] = useState<Set<string>>(new Set());
  const [pendingAppliedJobIds, setPendingAppliedJobIds] = useState<Set<string>>(new Set());
  const [saveAuthModalOpen, setSaveAuthModalOpen] = useState(false);
  const [pendingAppliedConfirmJobId, setPendingAppliedConfirmJobId] = useState<string | null>(null);

  const {
    isSignInPromptOpen,
    dismissSignInPrompt,
    applyToJob: handleApply,
  } = useJobApply({
    isAuthenticated,
    onToast: setActionToast,
    onAuthenticatedOpened: setPendingAppliedConfirmJobId,
  });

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
    setSavedJobIds,
    setAppliedJobIds,
    dismissSignInPrompt,
    setSaveAuthModalOpen,
    setActionToast,
    setPendingAppliedConfirmJobId,
    handleToggleSave,
    handleToggleApplied,
    confirmApplied,
    handleApply,
  };
}
