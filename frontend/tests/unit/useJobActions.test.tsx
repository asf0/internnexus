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

  describe('anonymous apply', () => {
    const jobId = '75079d3a-4ffb-4ffb-9340-8f74cdfe73bf';

    beforeEach(() => localStorage.clear());
    afterEach(() => vi.restoreAllMocks());

    function setup() {
      const placeholder = { closed: false, location: { href: '' }, close: vi.fn() };
      const openSpy = vi.spyOn(window, 'open').mockReturnValue(placeholder as unknown as Window);
      actions.trackJobClick.mockResolvedValue({ apply_url: 'x', job_id: jobId });
      const hook = renderHook(() =>
        useJobActions({ isAuthenticated: false, initialSavedJobIds: [], initialAppliedJobIds: [] })
      );
      return { openSpy, placeholder, hook };
    }

    it('opens the apply URL immediately, tracks, and offers the sign-in prompt', async () => {
      const { openSpy, placeholder, hook } = setup();
      await act(async () => {
        await hook.result.current.handleApply(jobId, 'https://example.com/raw');
      });
      expect(placeholder.location.href).toBe('https://example.com/raw?utm_source=internnexus');
      expect(openSpy).toHaveBeenCalledWith('', '_blank');
      expect(actions.trackJobClick).toHaveBeenCalledWith(jobId);
      expect(hook.result.current.isSignInPromptOpen).toBe(true);
    });

    it('does not delay the apply when tracking rejects', async () => {
      const { openSpy, placeholder, hook } = setup();
      let rejectTrack!: (reason?: unknown) => void;
      actions.trackJobClick.mockReturnValue(
        new Promise<never>((_resolve, reject) => {
          rejectTrack = reject;
        })
      );

      await act(async () => {
        await hook.result.current.handleApply(jobId, 'https://example.com/raw');
      });
      // Navigation and sign-in prompt happen immediately while tracking is still pending.
      expect(openSpy).toHaveBeenCalledOnce();
      expect(placeholder.location.href).toBe('https://example.com/raw?utm_source=internnexus');
      expect(hook.result.current.isSignInPromptOpen).toBe(true);

      // Rejecting the background click-tracking call must not produce an unhandled rejection.
      rejectTrack(new Error('offline'));
      await new Promise((resolve) => setTimeout(resolve, 0));
    });

    it('shows the popup-blocked toast once, without tracking, when the placeholder is null', async () => {
      const { openSpy, hook } = setup();
      openSpy.mockReturnValue(null);
      await act(async () => {
        await hook.result.current.handleApply(jobId, 'https://example.com/raw');
      });
      expect(openSpy).toHaveBeenCalledTimes(1);
      expect(hook.result.current.actionToast?.message).toMatch(/Popup blocked/);
      expect(actions.trackJobClick).not.toHaveBeenCalled();
      expect(hook.result.current.isSignInPromptOpen).toBe(false);
    });

    it('still opens and prompts when tracking resolves to an error', async () => {
      const { placeholder, hook } = setup();
      actions.trackJobClick.mockResolvedValue({ error: 'Failed to track click' });
      await act(async () => {
        await hook.result.current.handleApply(jobId, 'https://example.com/raw');
      });
      expect(placeholder.location.href).toBe('https://example.com/raw?utm_source=internnexus');
      expect(hook.result.current.isSignInPromptOpen).toBe(true);
    });

    it('stays hidden after dismissal', async () => {
      const { hook } = setup();
      await act(async () => {
        await hook.result.current.handleApply(jobId, 'https://example.com/raw');
      });
      act(() => hook.result.current.dismissSignInPrompt());
      expect(hook.result.current.isSignInPromptOpen).toBe(false);
      await act(async () => {
        await hook.result.current.handleApply(jobId, 'https://example.com/raw');
      });
      expect(hook.result.current.isSignInPromptOpen).toBe(false);
    });

    it('shows an error and no prompt for an invalid URL', async () => {
      const { openSpy, hook } = setup();
      await act(async () => {
        await hook.result.current.handleApply(jobId, 'javascript:alert(1)');
      });
      expect(openSpy).not.toHaveBeenCalled();
      expect(actions.trackJobClick).not.toHaveBeenCalled();
      expect(hook.result.current.actionToast?.type).toBe('error');
      expect(hook.result.current.isSignInPromptOpen).toBe(false);
    });
  });

  describe('confirmApplied', () => {
    const setup = () =>
      renderHook(() =>
        useJobActions({
          isAuthenticated: true,
          initialSavedJobIds: [],
          initialAppliedJobIds: [],
        })
      );

    it('marks the job applied, tracks it as pending meanwhile, and clears its own prompt', async () => {
      let resolveApply: (value: { success: boolean }) => void = () => {};
      actions.markApplied.mockReturnValue(
        new Promise((resolve) => {
          resolveApply = resolve;
        })
      );
      const { result } = setup();
      act(() => result.current.setPendingAppliedConfirmJobId('job-1'));

      let pending!: Promise<void>;
      act(() => {
        pending = result.current.confirmApplied('job-1');
      });
      expect(result.current.pendingAppliedJobIds.has('job-1')).toBe(true);
      expect(result.current.pendingAppliedConfirmJobId).toBe('job-1');

      await act(async () => {
        resolveApply({ success: true });
        await pending;
      });

      expect(result.current.appliedJobIds.has('job-1')).toBe(true);
      expect(result.current.pendingAppliedJobIds.has('job-1')).toBe(false);
      expect(result.current.pendingAppliedConfirmJobId).toBeNull();
      expect(result.current.actionToast).toEqual({
        type: 'success',
        message: 'Job marked as applied.',
      });
    });

    it('leaves a newer prompt for another job in place', async () => {
      let resolveApply: (value: { success: boolean }) => void = () => {};
      actions.markApplied.mockReturnValue(
        new Promise((resolve) => {
          resolveApply = resolve;
        })
      );
      const { result } = setup();
      act(() => result.current.setPendingAppliedConfirmJobId('job-1'));

      let pending!: Promise<void>;
      act(() => {
        pending = result.current.confirmApplied('job-1');
      });
      // The apply click on another card opens its prompt while job-1 is in flight.
      act(() => result.current.setPendingAppliedConfirmJobId('job-2'));

      await act(async () => {
        resolveApply({ success: true });
        await pending;
      });

      expect(result.current.pendingAppliedConfirmJobId).toBe('job-2');
    });

    it('clears its own prompt and reports the error when the request fails', async () => {
      actions.markApplied.mockResolvedValue({ success: false, error: 'Service unavailable' });
      const { result } = setup();
      act(() => result.current.setPendingAppliedConfirmJobId('job-1'));

      await act(async () => {
        await result.current.confirmApplied('job-1');
      });

      expect(result.current.appliedJobIds.has('job-1')).toBe(false);
      expect(result.current.pendingAppliedConfirmJobId).toBeNull();
      expect(result.current.actionToast).toEqual({
        type: 'error',
        message: 'Service unavailable',
      });
    });
  });
});
