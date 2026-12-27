'use client';

import { getProviders, signIn } from 'next-auth/react';
import { useState, useEffect } from 'react';
import { Modal } from '@/components/modals';
import { Alert } from '@/components/ui';
import { OAuthButtons, type OAuthProviderName } from './OAuthButtons';

interface AuthModalProps {
  readonly isOpen: boolean;
  readonly onClose: () => void;
  readonly callbackUrl?: string;
  /** Shown when the modal opens, e.g. why the sign-in just attempted was refused. */
  readonly initialError?: string;
}

async function loadOAuthProviders(): Promise<OAuthProviderName[]> {
  const providers = await getProviders();
  return Object.keys(providers ?? {}).filter(
    (provider): provider is OAuthProviderName => provider === 'github' || provider === 'google'
  );
}

export default function AuthModal({ isOpen, onClose, callbackUrl, initialError }: AuthModalProps) {
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [oauthProviders, setOAuthProviders] = useState<OAuthProviderName[] | null>(null);
  const [providersError, setProvidersError] = useState(false);

  useEffect(() => {
    if (isOpen) {
      setError(initialError ?? null);
      setIsLoading(false);
    }
  }, [isOpen, initialError]);

  useEffect(() => {
    if (!isOpen) return;
    let active = true;
    setOAuthProviders(null);
    setProvidersError(false);

    loadOAuthProviders()
      .then((enabled) => {
        if (!active) return;
        setOAuthProviders(enabled);
      })
      .catch(() => {
        if (!active) return;
        setProvidersError(true);
        setOAuthProviders([]);
      });

    return () => {
      active = false;
    };
  }, [isOpen]);

  const handleOAuthSignIn = async (provider: 'github' | 'google') => {
    setIsLoading(true);
    setError(null);
    try {
      await signIn(provider, callbackUrl ? { callbackUrl } : undefined);
    } catch {
      setError('Failed to sign in. Please try again.');
      setIsLoading(false);
    }
  };

  return (
    <Modal
      isOpen={isOpen}
      onClose={onClose}
      title={
        <>
          Welcome to InternNexus
          <span className="text-foreground-muted mt-1 block text-sm font-normal">
            Sign in to continue your job search
          </span>
        </>
      }
      size="md"
    >
      {error && (
        <Alert type="error" className="mb-4">
          {error}
        </Alert>
      )}

      {oauthProviders === null && (
        <p className="text-foreground-muted py-4 text-center text-sm">Loading sign-in options…</p>
      )}

      {providersError && (
        <Alert type="error">Unable to load sign-in providers. Please try again.</Alert>
      )}

      {oauthProviders !== null && oauthProviders.length > 0 && (
        <OAuthButtons
          isLoading={isLoading}
          providers={oauthProviders}
          onSignIn={handleOAuthSignIn}
        />
      )}

      {oauthProviders !== null && !providersError && oauthProviders.length === 0 && (
        <p className="text-foreground-muted mt-4 text-center text-xs">
          No sign-in providers are currently configured.
        </p>
      )}
    </Modal>
  );
}
