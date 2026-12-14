'use client';

import { useSyncExternalStore } from 'react';
import { formatAdminDateTime, formatRelativeTime } from '@/lib/admin-utils';

const noopSubscribe = () => () => {};

interface AdminTimeProps {
  readonly value: string | null | undefined;
  /** `datetime`: local date and time with zone. `relative`: "3 h ago". */
  readonly mode?: 'datetime' | 'relative';
  readonly fallback?: string;
}

/**
 * Timestamps for client components. The server (UTC) and the browser (local
 * zone, its own clock) would format differently and break hydration, so the
 * first render prints UTC on both sides and the browser then switches to
 * local or relative time. The full local time is always in the tooltip.
 */
export function AdminTime({ value, mode = 'datetime', fallback }: AdminTimeProps) {
  const hydrated = useSyncExternalStore(
    noopSubscribe,
    () => true,
    () => false
  );
  const empty = fallback ?? (mode === 'relative' ? 'never' : '—');
  if (!value) return <>{empty}</>;
  if (!hydrated) {
    return (
      <time dateTime={value} className="whitespace-nowrap">
        {formatAdminDateTime(value, empty, 'UTC')}
      </time>
    );
  }
  const absolute = formatAdminDateTime(value, empty);
  return (
    <time dateTime={value} title={absolute} className="whitespace-nowrap">
      {mode === 'relative' ? formatRelativeTime(value) : absolute}
    </time>
  );
}
