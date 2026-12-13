import type { Metadata } from 'next';
import Link from 'next/link';
import { Wrench } from 'lucide-react';
import { adminSignInPath, getMaintenanceStatus } from '@/lib/maintenance.server';
import { SITE_NAME } from '@/lib/seo';

export const dynamic = 'force-dynamic';

export const metadata: Metadata = {
  title: 'Down for maintenance',
  robots: { index: false, follow: false },
};

const DEFAULT_MESSAGE = 'We are doing some scheduled maintenance and will be back shortly.';

export default async function MaintenancePage() {
  const status = await getMaintenanceStatus();

  // No redirect when the flag reads "off": the proxy keeps its own cached copy
  // and could rewrite "/" straight back here, looping the browser.
  if (!status.enabled) {
    return (
      <main className="flex min-h-screen flex-col items-center justify-center p-6 text-center">
        <h1 className="text-foreground mb-3 text-2xl font-bold">We&apos;re back</h1>
        <Link href="/" className="text-accent font-medium underline">
          Go to {SITE_NAME}
        </Link>
      </main>
    );
  }

  return (
    <main className="flex min-h-screen flex-col items-center justify-center p-6 text-center">
      <Wrench className="text-warning mb-4 h-12 w-12" aria-hidden="true" />
      <p className="text-foreground-muted mb-2 text-sm font-semibold tracking-wide uppercase">
        {SITE_NAME}
      </p>
      <h1 className="text-foreground mb-3 text-2xl font-bold">Down for maintenance</h1>
      <p className="text-foreground-secondary max-w-md whitespace-pre-line">
        {status.message || DEFAULT_MESSAGE}
      </p>
      <p className="text-foreground-muted mt-6 text-sm">Please check back in a few minutes.</p>
      <a href={adminSignInPath()} className="text-foreground-muted mt-10 text-xs underline">
        Admin sign-in
      </a>
    </main>
  );
}
