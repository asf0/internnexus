'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';
import { useEffect, useState, useSyncExternalStore } from 'react';

// Must match MAINTENANCE_PREVIEW_COOKIE in lib/maintenance.server.ts (not
// imported: that module is server-only).
const PREVIEW_COOKIE = 'inx_maintenance_preview';
const RECHECK_INTERVAL_MS = 30_000;

function hasPreviewCookie(): boolean {
  return document.cookie.split('; ').some((part) => part === `${PREVIEW_COOKIE}=1`);
}

function clearPreviewCookie(): void {
  const secure = window.location.protocol === 'https:' ? '; secure' : '';
  document.cookie = `${PREVIEW_COOKIE}=; path=/; max-age=0; samesite=lax${secure}`;
}

// The cookie only changes on navigation (which re-renders this component) or
// when the recheck below clears it (which bumps state to re-render).
const subscribe = () => () => {};

/** Tells an admin that only admins can see the site while maintenance is on. */
export function MaintenancePreviewBanner() {
  const pathname = usePathname();
  const previewing = useSyncExternalStore(subscribe, hasPreviewCookie, () => false);
  // Bumped after clearing the cookie so this re-renders and re-reads it. If
  // maintenance is switched back on, the proxy sets the cookie again.
  const [, setCleared] = useState(0);
  // The admin panel has its own maintenance banner.
  const visible = previewing && !pathname?.startsWith('/admin');

  // Client-side navigations can be served from the router cache without
  // reaching the proxy, so the proxy alone cannot clear the cookie promptly.
  // While the banner shows, ask the public status endpoint whether
  // maintenance is still on, and drop the banner as soon as it is not.
  useEffect(() => {
    if (!visible) return;
    let cancelled = false;
    const check = async () => {
      // A hidden tab re-checks when it becomes visible again.
      if (document.visibilityState !== 'visible') return;
      try {
        const response = await fetch('/api/maintenance', { cache: 'no-store' });
        if (!response.ok) return;
        const body = (await response.json()) as { enabled?: unknown };
        if (!cancelled && body.enabled === false) {
          clearPreviewCookie();
          setCleared((n) => n + 1);
        }
      } catch {
        // Keep the banner: a failed check says nothing about maintenance.
      }
    };
    void check();
    const interval = window.setInterval(check, RECHECK_INTERVAL_MS);
    const onVisible = () => {
      if (document.visibilityState === 'visible') void check();
    };
    document.addEventListener('visibilitychange', onVisible);
    return () => {
      cancelled = true;
      window.clearInterval(interval);
      document.removeEventListener('visibilitychange', onVisible);
    };
  }, [visible]);

  if (!visible) return null;

  return (
    <div
      role="status"
      className="sticky top-0 z-[200] border-b border-red-300 bg-red-50 px-4 py-2 text-center text-sm text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-200"
    >
      <strong>Maintenance mode is on.</strong> Only admins can see the site.{' '}
      {/* No prefetch: it would render the admin layout (session and admin
          checks against the backend) on every public page view. */}
      <Link href="/admin/maintenance" prefetch={false} className="font-medium underline">
        Manage
      </Link>
    </div>
  );
}
