import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import JobList from '@/components/jobs/JobList';

const hook = vi.hoisted(() => ({ value: {} as Record<string, unknown> }));

vi.mock('@/components/jobs/useJobList', () => ({ useJobList: () => hook.value }));
vi.mock('next/dynamic', () => ({ default: () => () => null }));
vi.mock('@/components/jobs/JobDetailPanelContainer', () => ({
  JobDetailPanelContainer: () => null,
}));
vi.mock('@/components/jobs/SignInPrompt', () => ({ SignInPrompt: () => null }));

function state(overrides: Record<string, unknown> = {}) {
  return {
    jobs: [],
    total: 0,
    totalPagesComputed: 1,
    isLoading: false,
    isLoadingMore: false,
    listError: null,
    selectedJob: null,
    selectedSlug: null,
    matchScoresMap: new Map(),
    savedJobIds: new Set(),
    appliedJobIds: new Set(),
    pendingSaveJobIds: new Set(),
    pendingAppliedJobIds: new Set(),
    isSignInPromptOpen: false,
    saveAuthModalOpen: false,
    actionToast: null,
    pendingAppliedConfirmJobId: 'job-1',
    confirmApplied: vi.fn(),
    setPendingAppliedConfirmJobId: vi.fn(),
    setActionToast: vi.fn(),
    buildPageUrl: (page: number) => `/?page=${page}`,
    ...overrides,
  };
}

afterEach(cleanup);

describe('JobList "Did you apply?" prompt', () => {
  it('confirms through the shared handler for the prompted job', () => {
    const confirmApplied = vi.fn();
    hook.value = state({ confirmApplied });
    render(<JobList currentPage={1} isAuthenticated />);

    fireEvent.click(screen.getByRole('button', { name: 'Yes, I applied' }));

    expect(confirmApplied).toHaveBeenCalledWith('job-1');
  });

  it('disables the confirm button while that job is being saved as applied', () => {
    hook.value = state({ pendingAppliedJobIds: new Set(['job-1']) });
    render(<JobList currentPage={1} isAuthenticated />);

    expect(screen.getByRole('button', { name: 'Yes, I applied' })).toBeDisabled();
  });

  it('keeps the button enabled when only another job is in flight', () => {
    hook.value = state({ pendingAppliedJobIds: new Set(['job-2']) });
    render(<JobList currentPage={1} isAuthenticated />);

    expect(screen.getByRole('button', { name: 'Yes, I applied' })).toBeEnabled();
  });

  it('hides the mobile Load more button when hasMore is false even if jobs.length < total', () => {
    hook.value = state({
      jobs: [{ id: 'job-1', title: 'Intern', company: 'Acme', location: 'Remote' }],
      total: 50,
      totalPagesComputed: 3,
      hasMore: false,
      pendingAppliedConfirmJobId: null,
    });
    render(<JobList currentPage={3} isAuthenticated />);

    expect(screen.queryByRole('button', { name: /Load .* more/i })).not.toBeInTheDocument();
  });
});
