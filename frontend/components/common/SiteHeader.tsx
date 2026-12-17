import Link from 'next/link';
import { Suspense } from 'react';
import { auth } from '@/auth';
import { loadUnreadCount } from '@/lib/home-state.server';
import { SiteNav } from './SiteNav';
import UserMenu from './UserMenu';

/** Session and unread count: streamed so the page never waits on the backend. */
async function HeaderAccount() {
  const session = await auth();
  const unreadCount = session?.user ? await loadUnreadCount() : 0;
  // UserMenu reads ?auth=required&callbackUrl= with useSearchParams.
  return <UserMenu user={session?.user} unreadCount={unreadCount} />;
}

/**
 * Header shared by every public page, so visitors who land on a job, company
 * or category page from search can still navigate and sign in.
 */
export function SiteHeader() {
  return (
    <header className="border-border border-b">
      <div className="mx-auto flex w-full max-w-(--breakpoint-2xl) flex-wrap items-center gap-x-6 gap-y-2 px-4 py-3 sm:px-6 lg:px-8">
        <Link
          href="/"
          className="text-foreground focus-visible:ring-focus-ring rounded-sm text-xl font-bold tracking-tight transition-opacity hover:opacity-80 focus-visible:ring-2 focus-visible:outline-none"
        >
          InternNexus
        </Link>
        <SiteNav />
        <div className="ml-auto">
          <Suspense fallback={<div className="h-10 w-20" aria-hidden="true" />}>
            <HeaderAccount />
          </Suspense>
        </div>
      </div>
    </header>
  );
}
