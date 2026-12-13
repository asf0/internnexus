'use client';

import { useCallback, useEffect, useState } from 'react';
import dynamic from 'next/dynamic';
import { ExternalLink } from 'lucide-react';
import { Button, Toast } from '@/components/ui';
import {
  clearPendingApplyStorage,
  openPlaceholderWindow,
  readPendingApply,
  storePendingApply,
} from '@/lib/pending-apply';
import { toSafeHttpUrl } from '@/lib/utils';
import { trackJobClick } from '@/app/actions/jobs';

const AuthModal = dynamic(() => import('@/components/auth/AuthModal'), { ssr: false });

interface ApplyNowAuthButtonProps {
  readonly jobId: string;
  readonly applyUrl: string;
  readonly isAuthenticated: boolean;
}

export default function ApplyNowAuthButton({
  jobId,
  applyUrl,
  isAuthenticated,
}: ApplyNowAuthButtonProps) {
  const [isAuthModalOpen, setIsAuthModalOpen] = useState(false);
  const [pendingApplyUrl, setPendingApplyUrl] = useState<string | null>(null);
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

    const openedWindow = window.open(safeUrl, '_blank', 'noopener,noreferrer');
    if (!openedWindow) {
      setApplyToastMessage(
        'Popup blocked. Please allow popups for this site, then try Apply again.'
      );
      return false;
    }
    return true;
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

  const handleClick = useCallback(() => {
    if (isAuthenticated) {
      handleAuthenticatedClick();
      return;
    }

    const safeApplyUrl = toSafeHttpUrl(applyUrl);
    if (!safeApplyUrl) {
      setApplyToastMessage('This apply link is invalid or unsupported.');
      return;
    }

    setPendingApplyUrl(safeApplyUrl);
    storePendingApply(safeApplyUrl, jobId);
    setIsAuthModalOpen(true);
  }, [applyUrl, jobId, isAuthenticated, handleAuthenticatedClick]);

  const handleAuthSuccess = useCallback(
    async (applyWindow?: Window | null) => {
      const stored = readPendingApply();
      const urlToOpen = pendingApplyUrl || stored?.url;
      const storedJobId = stored?.jobId ?? (pendingApplyUrl ? jobId : null);

      if (!urlToOpen) {
        setIsAuthModalOpen(false);
        return;
      }

      // Track the click after auth
      if (storedJobId) {
        try {
          const result = await trackJobClick(storedJobId);
          if (!('error' in result)) {
            openApplyUrl(result.apply_url, applyWindow);
            clearPendingApplyStorage();
            setPendingApplyUrl(null);
            setIsAuthModalOpen(false);
            return;
          }
        } catch {
          // Fall through to use original URL
        }
      }

      openApplyUrl(urlToOpen, applyWindow);
      clearPendingApplyStorage();
      setPendingApplyUrl(null);
      setIsAuthModalOpen(false);
    },
    [openApplyUrl, pendingApplyUrl, jobId]
  );

  useEffect(() => {
    if (!isAuthenticated) return;

    const pending = readPendingApply();
    if (!pending) return;
    const { url: storedApplyUrl, jobId: storedJobId } = pending;

    // Track click and open URL after auth
    const openAfterAuth = async () => {
      if (storedJobId) {
        try {
          const result = await trackJobClick(storedJobId);
          if (!('error' in result)) {
            openApplyUrl(result.apply_url);
            clearPendingApplyStorage();
            setPendingApplyUrl(null);
            setIsAuthModalOpen(false);
            return;
          }
        } catch {
          // Fall through to use original URL
        }
      }

      openApplyUrl(storedApplyUrl);
      clearPendingApplyStorage();
      setPendingApplyUrl(null);
      setIsAuthModalOpen(false);
    };

    openAfterAuth();
  }, [isAuthenticated, openApplyUrl]);

  useEffect(() => {
    if (!applyToastMessage) return;
    const timeoutId = window.setTimeout(() => setApplyToastMessage(null), 5000);
    return () => window.clearTimeout(timeoutId);
  }, [applyToastMessage]);

  return (
    <>
      {isAuthenticated ? (
        <Button type="button" size="lg" onClick={handleAuthenticatedClick} disabled={isLoading}>
          {isLoading ? 'Opening…' : 'Apply Now'}
          <ExternalLink className="h-4 w-4" />
        </Button>
      ) : (
        <Button type="button" size="lg" onClick={handleClick}>
          Apply Now
          <ExternalLink className="h-4 w-4" />
        </Button>
      )}

      {isAuthModalOpen && (
        <AuthModal
          isOpen={isAuthModalOpen}
          onClose={() => {
            setIsAuthModalOpen(false);
            setPendingApplyUrl(null);
            clearPendingApplyStorage();
          }}
          defaultMode="login"
          onAuthSuccess={handleAuthSuccess}
          intent="apply"
        />
      )}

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
