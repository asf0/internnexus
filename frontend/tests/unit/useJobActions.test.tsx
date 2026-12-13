import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useJobActions } from '@/components/jobs/useJobActions';

const actions = vi.hoisted(() => ({
  saveJob: vi.fn(),
  unsaveJob: vi.fn(),
  markApplied: vi.fn(),
  unmarkApplied: vi.fn(),
  trackJobClick: vi.fn(),
}));

vi.mock('@/app/actions/user', () => ({
  saveJob: actions.saveJob,
  unsaveJob: actions.unsaveJob,
  markApplied: actions.markApplied,
  unmarkApplied: actions.unmarkApplied,
}));

vi.mock('@/app/actions/jobs', () => ({
  trackJobClick: actions.trackJobClick,
}));

describe('useJobActions', () => {
  beforeEach(() => {
    Object.values(actions).forEach((mock) => mock.mockReset());
  });

  afterEach(() => {
    cleanup();
  });

  it('shows pending and success feedback while saving a job', async () => {
    let resolveSave: (value: { success: boolean }) => void = () => {};
    actions.saveJob.mockReturnValue(
      new Promise((resolve) => {
        resolveSave = resolve;
      })
    );
    const { result } = renderHook(() =>
      useJobActions({
        isAuthenticated: true,
        initialSavedJobIds: [],
        initialAppliedJobIds: [],
      })
    );

    let savePromise!: Promise<void>;
    act(() => {
      savePromise = result.current.handleToggleSave('job-1', true);
    });
    expect(result.current.pendingSaveJobIds.has('job-1')).toBe(true);

    await act(async () => {
      resolveSave({ success: true });
      await savePromise;
    });

    expect(result.current.savedJobIds.has('job-1')).toBe(true);
    expect(result.current.pendingSaveJobIds.has('job-1')).toBe(false);
    expect(result.current.actionToast).toEqual({ type: 'success', message: 'Job saved.' });
  });

  it('surfaces backend failures when marking an application', async () => {
    actions.markApplied.mockResolvedValue({ success: false, error: 'Service unavailable' });
    const { result } = renderHook(() =>
      useJobActions({
        isAuthenticated: true,
        initialSavedJobIds: [],
        initialAppliedJobIds: [],
      })
    );

    await act(async () => {
      await result.current.handleToggleApplied('job-1', true);
    });

    expect(result.current.appliedJobIds.has('job-1')).toBe(false);
    expect(result.current.actionToast).toEqual({
      type: 'error',
      message: 'Service unavailable',
    });
  });

  it('explains that application tracking requires sign-in', async () => {
    const { result } = renderHook(() =>
      useJobActions({
        isAuthenticated: false,
        initialSavedJobIds: [],
        initialAppliedJobIds: [],
      })
    );

    await act(async () => {
      await result.current.handleToggleApplied('job-1', true);
    });

    await waitFor(() => {
      expect(result.current.actionToast).toEqual({
        type: 'info',
        message: 'Sign in to track your applications.',
      });
    });
    expect(actions.markApplied).not.toHaveBeenCalled();
  });

  describe('handleApply', () => {
    const jobId = '75079d3a-4ffb-4ffb-9340-8f74cdfe73bf';

    function setup() {
      const placeholder = { closed: false, location: { href: '' }, close: vi.fn() };
      const openSpy = vi.spyOn(window, 'open').mockReturnValue(placeholder as unknown as Window);
      const hook = renderHook(() =>
        useJobActions({ isAuthenticated: true, initialSavedJobIds: [], initialAppliedJobIds: [] })
      );
      return { placeholder, openSpy, hook };
    }

    afterEach(() => vi.restoreAllMocks());

    it('opens the tab before tracking resolves, then navigates it to the tracked URL', async () => {
      const { placeholder, openSpy, hook } = setup();
      let resolveTrack: (value: unknown) => void = () => {};
      actions.trackJobClick.mockReturnValue(
        new Promise((resolve) => {
          resolveTrack = resolve;
        })
      );

      let applyPromise!: Promise<void>;
      act(() => {
        applyPromise = hook.result.current.handleApply(jobId, 'https://example.com/raw');
      });
      expect(openSpy).toHaveBeenCalledTimes(1);

      await act(async () => {
        resolveTrack({ apply_url: 'https://example.com/tracked', job_id: jobId });
        await applyPromise;
      });
      expect(placeholder.location.href).toBe('https://example.com/tracked');
      expect(openSpy).toHaveBeenCalledTimes(1);
    });

    it('still applies with the original URL when tracking throws', async () => {
      const { placeholder, hook } = setup();
      actions.trackJobClick.mockRejectedValue(new Error('offline'));

      await act(async () => {
        await hook.result.current.handleApply(jobId, 'https://example.com/raw');
      });
      expect(placeholder.location.href).toBe('https://example.com/raw');
    });

    it('closes the placeholder when the apply URL is unsafe', async () => {
      const { placeholder, hook } = setup();
      actions.trackJobClick.mockResolvedValue({ error: 'x' });

      await act(async () => {
        await hook.result.current.handleApply(jobId, 'javascript:alert(1)');
      });
      expect(placeholder.close).toHaveBeenCalled();
      expect(hook.result.current.actionToast?.type).toBe('error');
    });
  });

  it('ignores a stale pending apply when the user becomes authenticated', async () => {
    sessionStorage.setItem('pendingApplyUrl', 'https://example.com/apply');
    sessionStorage.setItem('pendingApplyJobId', 'job-1');
    sessionStorage.setItem('pendingApplyCreatedAt', String(Date.now() - 11 * 60 * 1000));
    const openSpy = vi.spyOn(window, 'open').mockReturnValue(null);

    renderHook(() =>
      useJobActions({ isAuthenticated: true, initialSavedJobIds: [], initialAppliedJobIds: [] })
    );

    await Promise.resolve();
    expect(actions.trackJobClick).not.toHaveBeenCalled();
    expect(openSpy).not.toHaveBeenCalled();
    expect(sessionStorage.getItem('pendingApplyUrl')).toBeNull();
    openSpy.mockRestore();
  });
});
