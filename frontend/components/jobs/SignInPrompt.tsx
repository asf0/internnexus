'use client';

import { useEffect, useState } from 'react';
import dynamic from 'next/dynamic';
import { X } from 'lucide-react';
import { Button } from '@/components/ui';

const AuthModal = dynamic(() => import('@/components/auth/AuthModal'), { ssr: false });

interface SignInPromptProps {
  /** Called when the prompt is dismissed or the user starts signing in. */
  readonly onDismiss: () => void;
}

/**
 * Soft, non-blocking prompt shown after an anonymous apply. The apply has
 * already happened; this only offers an account.
 */
export function SignInPrompt({ onDismiss }: SignInPromptProps) {
  const [isAuthModalOpen, setIsAuthModalOpen] = useState(false);
  // The live region is mounted first and its content inserted afterwards:
  // text that arrives together with a fresh live region is often not announced.
  const [isContentVisible, setIsContentVisible] = useState(false);
  useEffect(() => setIsContentVisible(true), []);

  return (
    <>
      {/* bottom-28 stacks it above Toast (fixed right-4 bottom-4) so both stay readable. */}
      <div
        className="fixed right-4 bottom-28 z-[120] w-[calc(100vw-2rem)] max-w-sm"
        role="status"
        aria-live="polite"
      >
        {isContentVisible && !isAuthModalOpen && (
          <div className="border-border bg-surface rounded-xl border p-4 shadow-xl">
            <div className="flex items-start justify-between gap-3">
              <p className="text-sm">Sign in to save jobs and track your applications.</p>
              <button
                type="button"
                onClick={onDismiss}
                aria-label="Dismiss sign-in prompt"
                className="rounded-md p-1 transition-colors hover:bg-black/10 dark:hover:bg-white/10"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <Button
              type="button"
              size="sm"
              className="mt-3"
              onClick={() => setIsAuthModalOpen(true)}
            >
              Sign in
            </Button>
          </div>
        )}
      </div>

      {isAuthModalOpen && (
        <AuthModal
          isOpen
          onClose={() => {
            setIsAuthModalOpen(false);
            onDismiss();
          }}
          defaultMode="login"
        />
      )}
    </>
  );
}
