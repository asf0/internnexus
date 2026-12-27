'use client';

import { useMemo } from 'react';
import { useMatchState } from '@/lib/hooks/useMatchState';
import { useJobListData } from './useJobListData';
import { useJobSelection } from './useJobSelection';
import { useJobDetail } from './useJobDetail';
import { useJobActions } from './useJobActions';
import type { JobSummary } from '@/lib/types/job';

interface UseJobListProps {
  readonly jobs: JobSummary[] | undefined;
  readonly total: number | undefined;
  readonly totalPages: number | undefined;
  readonly currentPage: number;
  readonly matched: boolean;
  readonly isAuthenticated: boolean;
  readonly initialSavedJobIds: string[];
  readonly initialAppliedJobIds: string[];
}

export function useJobList({
  jobs: serverJobs,
  total: serverTotal,
  totalPages: serverTotalPages,
  currentPage,
  matched,
  isAuthenticated,
  initialSavedJobIds,
  initialAppliedJobIds,
}: UseJobListProps) {
  const {
    sessionId,
    matchScores: storedScores,
    clearMatches,
    isLoading: isMatchStateLoading,
  } = useMatchState();

  const {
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
    dismissSignInPrompt,
    setSaveAuthModalOpen,
    setPendingSaveJobId,
    setPendingSaveState,
    setActionToast,
    setPendingAppliedConfirmJobId,
    handleToggleSave,
    handleToggleApplied,
    confirmApplied,
    handleApply,
  } = useJobActions({ isAuthenticated, initialSavedJobIds, initialAppliedJobIds });

  const {
    jobs,
    pageScores,
    total,
    totalPagesComputed,
    hasMore,
    isLoading,
    isLoadingMore,
    listError,
    handleLoadMore,
  } = useJobListData({
    serverJobs,
    serverTotal,
    serverTotalPages,
    currentPage,
    matched,
    savedJobIds,
    sessionId,
    isMatchStateLoading,
    clearMatches,
  });

  // Storage only holds the first page of the original match.
  const matchScoresMap = useMemo(
    () => new Map([...storedScores, ...pageScores]),
    [storedScores, pageScores]
  );

  const { selectedSlug, selectedJob, handleJobClick, handleClose, buildPageUrl } =
    useJobSelection(jobs);
  const {
    detail: selectedJobDetail,
    isLoading: isJobDetailLoading,
    error: jobDetailError,
    isUnavailable: isJobUnavailable,
    retry: retryJobDetail,
  } = useJobDetail(selectedJob?.id ?? null);

  return {
    jobs,
    total,
    totalPagesComputed,
    hasMore,
    isLoading,
    isLoadingMore,
    listError,
    selectedJob,
    selectedJobDetail,
    isJobDetailLoading,
    jobDetailError,
    isJobUnavailable,
    retryJobDetail,
    selectedSlug,
    matchScoresMap,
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
    dismissSignInPrompt,
    setSaveAuthModalOpen,
    setPendingSaveJobId,
    setPendingSaveState,
    setSavedJobIds,
    setAppliedJobIds,
    setPendingAppliedConfirmJobId,
    setActionToast,
    handleLoadMore,
    handleJobClick,
    handleClose,
    handleToggleSave,
    handleToggleApplied,
    confirmApplied,
    handleApply,
    buildPageUrl,
  };
}
