'use client';

import { useEffect, useState } from 'react';
import { ExternalLink } from 'lucide-react';
import { Button, Toast } from '@/components/ui';
import { SignInPrompt } from './SignInPrompt';
import { useJobApply, type ApplyToast } from './useJobApply';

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
  const [applyToast, setApplyToast] = useState<ApplyToast | null>(null);
  const { isApplying, isSignInPromptOpen, dismissSignInPrompt, applyToJob } = useJobApply({
    isAuthenticated,
    allowSignInPrompt,
    onToast: setApplyToast,
  });

  useEffect(() => {
    if (!applyToast) return;
    const timeoutId = window.setTimeout(() => setApplyToast(null), 5000);
    return () => window.clearTimeout(timeoutId);
  }, [applyToast]);

  return (
    <>
      <Button
        type="button"
        size="lg"
        onClick={() => void applyToJob(jobId, applyUrl)}
        disabled={isAuthenticated && isApplying}
      >
        {isAuthenticated && isApplying ? 'Opening…' : 'Apply Now'}
        <ExternalLink className="h-4 w-4" />
      </Button>

      {isSignInPromptOpen && !isAuthenticated && <SignInPrompt onDismiss={dismissSignInPrompt} />}

      {applyToast && (
        <Toast
          type={applyToast.type}
          message={applyToast.message}
          onClose={() => setApplyToast(null)}
        />
      )}
    </>
  );
}
