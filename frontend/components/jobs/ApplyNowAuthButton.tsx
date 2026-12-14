'use client';

import { useCallback, useEffect, useState } from 'react';
import { ExternalLink } from 'lucide-react';
import { Button, Toast } from '@/components/ui';
import { openPlaceholderWindow, withUtmSource } from '@/lib/apply-window';
import { dismissSignInPrompt, shouldShowSignInPrompt } from '@/lib/signin-prompt';
import { toSafeHttpUrl } from '@/lib/utils';
import { trackJobClick } from '@/app/actions/jobs';
import { SignInPrompt } from './SignInPrompt';

interface ApplyNowAuthButtonProps {
  readonly jobId: string;
  readonly applyUrl: string;
  readonly isAuthenticated: boolean;
  /** Set false while the session state is unknown; defaults to true. */
  readonly allowSignInPrompt?: boolean;
}

export default function ApplyNowAuthButton({
  jobId,
  applyUrl,
  isAuthenticated,
  allowSignInPrompt = true,
}: ApplyNowAuthButtonProps) {
  const [isSignInPromptOpen, setIsSignInPromptOpen] = useState(false);
  const [applyToastMessage, setApplyToastMessage] = useState<string | null>(null);
  const [isLoading, setIsLoading] = useState(false);

  const openApplyUrl = useCallback((url: string, targetWindow?: Window | null) => {
    const safeUrl = toSafeHttpUrl(url);
    if (!safeUrl) {
      setApplyToastMessage('This apply link is invalid or unsupported.');
      if (targetWindow && !targetWindow.closed) targetWindow.close();
      return false;
    }

    if (targetWindow && !targetWindow.closed) {
      targetWindow.location.href = safeUrl;
      return true;
    }

    // No usable placeholder tab: the browser blocked the popup. Do not retry
    // with window.open(..., 'noopener'), which always returns null.
    setApplyToastMessage('Popup blocked. Please allow popups for this site, then try Apply again.');
    return false;
  }, []);

  const handleAuthenticatedClick = useCallback(async () => {
    if (isLoading) return;

    setIsLoading(true);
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
      setIsLoading(false);
    }
    openApplyUrl(targetUrl, applyWindow);
  }, [jobId, applyUrl, isLoading, openApplyUrl]);

  const handleAnonymousClick = useCallback(() => {
    // Anonymous visitors go straight to the employer; sign-in is only offered
    // afterwards and never blocks the apply.
    // Placeholder first: window.open with noopener always returns null, which
    // would be misread as a blocked popup.
    if (!toSafeHttpUrl(applyUrl)) {
      setApplyToastMessage('This apply link is invalid or unsupported.');
      return;
    }
    if (!openApplyUrl(withUtmSource(applyUrl), openPlaceholderWindow())) return;
    // Fire-and-forget: the backend accepts anonymous clicks.
    trackJobClick(jobId).catch(() => {});
    if (allowSignInPrompt && shouldShowSignInPrompt()) setIsSignInPromptOpen(true);
  }, [applyUrl, jobId, openApplyUrl, allowSignInPrompt]);

  const handleDismissPrompt = useCallback(() => {
    dismissSignInPrompt();
    setIsSignInPromptOpen(false);
  }, []);

  useEffect(() => {
    if (!applyToastMessage) return;
    const timeoutId = window.setTimeout(() => setApplyToastMessage(null), 5000);
    return () => window.clearTimeout(timeoutId);
  }, [applyToastMessage]);

  return (
    <>
      <Button
        type="button"
        size="lg"
        onClick={isAuthenticated ? handleAuthenticatedClick : handleAnonymousClick}
        disabled={isAuthenticated && isLoading}
      >
        {isAuthenticated && isLoading ? 'Opening…' : 'Apply Now'}
        <ExternalLink className="h-4 w-4" />
      </Button>

      {isSignInPromptOpen && !isAuthenticated && <SignInPrompt onDismiss={handleDismissPrompt} />}

      {applyToastMessage && (
        <Toast
          type="warning"
          message={applyToastMessage}
          onClose={() => setApplyToastMessage(null)}
        />
      )}
    </>
  );
}
