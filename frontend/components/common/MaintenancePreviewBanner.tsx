'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { useSyncExternalStore } from 'react';

// Must match MAINTENANCE_PREVIEW_COOKIE in lib/maintenance.server.ts (not
// imported: that module is server-only).
const PREVIEW_COOKIE = 'inx_maintenance_preview';

function hasPreviewCookie(): boolean {
  return document.cookie.split('; ').some((part) => part === `${PREVIEW_COOKIE}=1`);
}

// The cookie only changes on navigation, which re-renders this component.
const subscribe = () => () => {};

/** Tells an admin that only admins can see the site while maintenance is on. */
export function MaintenancePreviewBanner() {
  const pathname = usePathname();
  const previewing = useSyncExternalStore(subscribe, hasPreviewCookie, () => false);

  // The admin panel has its own maintenance banner.
  if (!previewing || pathname?.startsWith('/admin')) return null;

  return (
    <div
      role="status"
      className="sticky top-0 z-[200] border-b border-red-300 bg-red-50 px-4 py-2 text-center text-sm text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-200"
    >
      <strong>Maintenance mode is on.</strong> Only admins can see the site.{' '}
      <Link href="/admin/maintenance" className="font-medium underline">
        Manage
      </Link>
    </div>
  );
}
