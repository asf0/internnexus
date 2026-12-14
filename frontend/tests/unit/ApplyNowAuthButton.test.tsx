import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import ApplyNowAuthButton from '@/components/jobs/ApplyNowAuthButton';

const track = vi.hoisted(() => vi.fn());
vi.mock('@/app/actions/jobs', () => ({ trackJobClick: track }));
vi.mock('@/components/auth/AuthModal', () => ({
  default: () => <div role="dialog">auth modal</div>,
}));

const jobId = '75079d3a-4ffb-4ffb-9340-8f74cdfe73bf';

describe('ApplyNowAuthButton', () => {
  beforeEach(() => {
    localStorage.clear();
    track.mockReset();
    track.mockResolvedValue({ apply_url: 'https://example.com/tracked', job_id: jobId });
  });
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it('anonymous click opens the employer URL without a modal and shows the prompt', async () => {
    const placeholder = { closed: false, location: { href: '' }, close: vi.fn() };
    const openSpy = vi.spyOn(window, 'open').mockReturnValue(placeholder as unknown as Window);
    render(
      <ApplyNowAuthButton
        jobId={jobId}
        applyUrl="https://example.com/apply"
        isAuthenticated={false}
      />
    );

    fireEvent.click(screen.getByRole('button', { name: /Apply Now/ }));

    expect(openSpy).toHaveBeenCalledWith('', '_blank');
    expect(placeholder.location.href).toBe('https://example.com/apply?utm_source=internnexus');
    expect(track).toHaveBeenCalledWith(jobId);
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(await screen.findByRole('status')).toHaveTextContent(/Sign in to save jobs/);

    fireEvent.click(screen.getByRole('button', { name: 'Sign in' }));
    expect(await screen.findByRole('dialog')).toBeInTheDocument();
  });

  it('dismissal persists and suppresses the prompt on the next apply', () => {
    vi.spyOn(window, 'open').mockReturnValue({
      closed: false,
      location: { href: '' },
      close: vi.fn(),
    } as unknown as Window);
    const { unmount } = render(
      <ApplyNowAuthButton
        jobId={jobId}
        applyUrl="https://example.com/apply"
        isAuthenticated={false}
      />
    );
    fireEvent.click(screen.getByRole('button', { name: /Apply Now/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Dismiss sign-in prompt' }));
    expect(screen.queryByRole('status')).toBeNull();
    unmount();

    render(
      <ApplyNowAuthButton
        jobId={jobId}
        applyUrl="https://example.com/apply"
        isAuthenticated={false}
      />
    );
    fireEvent.click(screen.getByRole('button', { name: /Apply Now/ }));
    expect(screen.queryByRole('status')).toBeNull();
  });

  it('invalid URL shows the error toast, no tracking, no prompt', () => {
    const openSpy = vi.spyOn(window, 'open').mockReturnValue({
      closed: false,
      location: { href: '' },
      close: vi.fn(),
    } as unknown as Window);
    render(
      <ApplyNowAuthButton jobId={jobId} applyUrl="javascript:alert(1)" isAuthenticated={false} />
    );
    fireEvent.click(screen.getByRole('button', { name: /Apply Now/ }));
    expect(openSpy).not.toHaveBeenCalled();
    expect(track).not.toHaveBeenCalled();
    expect(screen.getByRole('alert')).toHaveTextContent(/invalid or unsupported/);
    expect(screen.queryByText(/Sign in to save jobs/)).toBeNull();
  });

  it('authenticated click navigates the placeholder to the tracked URL, no prompt', async () => {
    const placeholder = { closed: false, location: { href: '' }, close: vi.fn() };
    vi.spyOn(window, 'open').mockReturnValue(placeholder as unknown as Window);
    render(
      <ApplyNowAuthButton jobId={jobId} applyUrl="https://example.com/apply" isAuthenticated />
    );
    fireEvent.click(screen.getByRole('button', { name: /Apply Now/ }));
    await waitFor(() => expect(placeholder.location.href).toBe('https://example.com/tracked'));
    expect(screen.queryByRole('status')).toBeNull();
  });

  it('anonymous click with a blocked placeholder shows the popup toast without a second open', () => {
    const openSpy = vi.spyOn(window, 'open').mockReturnValue(null);
    render(
      <ApplyNowAuthButton
        jobId={jobId}
        applyUrl="https://example.com/apply"
        isAuthenticated={false}
      />
    );
    fireEvent.click(screen.getByRole('button', { name: /Apply Now/ }));
    expect(openSpy).toHaveBeenCalledTimes(1);
    expect(screen.getByRole('alert')).toHaveTextContent(/Popup blocked/);
    expect(track).not.toHaveBeenCalled();
    expect(screen.queryByText(/Sign in to save jobs/)).toBeNull();
  });

  it('anonymous click still opens the apply URL when tracking resolves to an error', async () => {
    track.mockResolvedValue({ error: 'Failed to track click' });
    const placeholder = { closed: false, location: { href: '' }, close: vi.fn() };
    vi.spyOn(window, 'open').mockReturnValue(placeholder as unknown as Window);
    render(
      <ApplyNowAuthButton
        jobId={jobId}
        applyUrl="https://example.com/apply"
        isAuthenticated={false}
      />
    );
    fireEvent.click(screen.getByRole('button', { name: /Apply Now/ }));
    await waitFor(() => expect(track).toHaveBeenCalledWith(jobId));
    expect(placeholder.location.href).toBe('https://example.com/apply?utm_source=internnexus');
    expect(screen.queryByRole('alert')).toBeNull();
    expect(await screen.findByText(/Sign in to save jobs/)).toBeInTheDocument();
  });

  it('does not show the sign-in prompt while the session is loading', () => {
    vi.spyOn(window, 'open').mockReturnValue({
      closed: false,
      location: { href: '' },
      close: vi.fn(),
    } as unknown as Window);
    render(
      <ApplyNowAuthButton
        jobId={jobId}
        applyUrl="https://example.com/apply"
        isAuthenticated={false}
        allowSignInPrompt={false}
      />
    );
    fireEvent.click(screen.getByRole('button', { name: /Apply Now/ }));
    expect(track).toHaveBeenCalledWith(jobId);
    expect(screen.queryByText(/Sign in to save jobs/)).toBeNull();
  });
});
