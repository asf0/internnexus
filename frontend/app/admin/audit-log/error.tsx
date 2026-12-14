'use client';

import { ErrorFallback } from '@/components/common/ErrorFallback';

export default function AdminAuditLogError({
  error,
  reset,
}: Readonly<{
  error: Error & { digest?: string };
  reset: () => void;
}>) {
  return (
    <ErrorFallback error={error} reset={reset} homeHref="/admin" homeLabel="Admin dashboard" />
  );
}
