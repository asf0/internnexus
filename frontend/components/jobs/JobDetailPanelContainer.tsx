'use client';

import { useEffect, useCallback, useRef, useSyncExternalStore } from 'react';
import JobDetailPanel from './JobDetailPanel';
import type { JobSummary } from '@/lib/types';
import type { JobDetailView } from './fetchJobDetail';

const FOCUSABLE_SELECTOR =
  'button, [href], input, select, textarea, [tabindex]:not([tabindex="-1"])';
/** Tailwind `lg`: from here the job opens in the side panel, not the dialog. */
const DESKTOP_MIN_WIDTH = 1024;

type ViewportMode = 'mobile' | 'desktop' | 'unknown';

function subscribeViewport(callback: () => void): () => void {
  window.addEventListener('resize', callback);
  const media =
    typeof window.matchMedia === 'function'
      ? window.matchMedia(`(min-width: ${DESKTOP_MIN_WIDTH}px)`)
      : null;
  media?.addEventListener?.('change', callback);
  return () => {
    window.removeEventListener('resize', callback);
    media?.removeEventListener?.('change', callback);
  };
}

function getViewportSnapshot(): ViewportMode {
  return window.innerWidth >= DESKTOP_MIN_WIDTH ? 'desktop' : 'mobile';
}

function getServerViewportSnapshot(): ViewportMode {
  return 'unknown';
}

interface JobDetailPanelContainerProps {
  readonly job: JobSummary | null;
  readonly detail: JobDetailView | null;
  readonly isLoading?: boolean;
  readonly error: string | null;
  readonly isUnavailable: boolean;
  readonly onRetry: () => void;
  readonly onClose: () => void;
  readonly isApplied?: boolean;
  readonly isAppliedPending?: boolean;
  readonly onToggleApplied?: (shouldApply: boolean) => void;
  readonly onApply?: (jobId: string, applyUrl: string) => Promise<void>;
  readonly triggerRef?: React.RefObject<HTMLElement | null>;
}

export function JobDetailPanelContainer({
  job,
  detail,
  isLoading = false,
  error,
  isUnavailable,
  onRetry,
  onClose,
  isApplied,
  isAppliedPending,
  onToggleApplied,
  onApply,
  triggerRef,
}: JobDetailPanelContainerProps) {
  const modalRef = useRef<HTMLDialogElement>(null);
  const sidePanelRef = useRef<HTMLDivElement>(null);
  const openerRef = useRef<HTMLElement | null>(null);
  const titleId = 'job-detail-title';
  const viewport = useSyncExternalStore(
    subscribeViewport,
    getViewportSnapshot,
    getServerViewportSnapshot
  );

  const handleClose = useCallback(() => {
    onClose();
  }, [onClose]);

  const isOpen = job !== null;
  const isMobile = viewport === 'mobile';
  const isDesktop = viewport === 'desktop';

  useEffect(() => {
    if (!isOpen) return;

    const handleEscape = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        handleClose();
      }
    };

    const handleTab = (e: KeyboardEvent) => {
      if (e.key !== 'Tab' || !modalRef.current) return;

      const focusableElements = modalRef.current.querySelectorAll(FOCUSABLE_SELECTOR);
      const firstElement = focusableElements[0] as HTMLElement;
      const lastElement = focusableElements[focusableElements.length - 1] as HTMLElement;

      if (e.shiftKey && document.activeElement === firstElement) {
        e.preventDefault();
        lastElement?.focus();
      } else if (!e.shiftKey && document.activeElement === lastElement) {
        e.preventDefault();
        firstElement?.focus();
      }
    };

    document.addEventListener('keydown', handleEscape);
    document.addEventListener('keydown', handleTab);
    return () => {
      document.removeEventListener('keydown', handleEscape);
      document.removeEventListener('keydown', handleTab);
    };
  }, [handleClose, isOpen]);

  // Only the mobile dialog covers the page, so only it locks the scroll and
  // takes focus, and only on open and close: switching jobs must leave both alone.
  // Resizing past DESKTOP_MIN_WIDTH flips isMobile to false and releases the lock.
  useEffect(() => {
    if (!isOpen || !isMobile) return;

    const previousActiveElement = document.activeElement as HTMLElement | null;
    const trigger = triggerRef?.current;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';

    const focusTimer = setTimeout(() => {
      modalRef.current
        ?.querySelector<HTMLElement>(FOCUSABLE_SELECTOR)
        ?.focus({ preventScroll: true });
    }, 0);

    return () => {
      clearTimeout(focusTimer);
      document.body.style.overflow = previousOverflow;
      if (window.innerWidth < DESKTOP_MIN_WIDTH) {
        (trigger ?? previousActiveElement)?.focus({ preventScroll: true });
      }
    };
  }, [isOpen, isMobile, triggerRef]);

  // The desktop panel never takes focus, but a keyboard user can tab into it.
  // Remember the card that opened the current job...
  const jobId = job?.id;
  useEffect(() => {
    if (!isOpen || !isDesktop) return;
    const active = document.activeElement;
    if (
      active instanceof HTMLElement &&
      active !== document.body &&
      !sidePanelRef.current?.contains(active)
    ) {
      openerRef.current = active;
    }
  }, [isOpen, isDesktop, jobId]);

  // ...and go back to it only if removing the panel dropped the focus.
  useEffect(() => {
    if (!isOpen) return;
    return () => {
      const opener = openerRef.current;
      openerRef.current = null;
      if (window.innerWidth >= DESKTOP_MIN_WIDTH && document.activeElement === document.body) {
        opener?.focus({ preventScroll: true });
      }
    };
  }, [isOpen]);

  if (!job && !isLoading) {
    return null;
  }

  if (viewport === 'unknown') {
    return null;
  }

  if (isMobile) {
    return (
      <>
        <div
          className="fixed inset-0 z-40 bg-black/50 lg:hidden"
          onClick={handleClose}
          aria-hidden="true"
        />
        <dialog
          open
          ref={modalRef}
          className="fixed inset-4 z-50 flex lg:hidden"
          aria-modal="true"
          aria-labelledby={titleId}
        >
          <div className="bg-surface w-full rounded-xl">
            <JobDetailPanel
              job={job}
              detail={detail}
              isLoading={isLoading}
              error={error}
              isUnavailable={isUnavailable}
              onRetry={onRetry}
              onClose={handleClose}
              isApplied={isApplied}
              isAppliedPending={isAppliedPending}
              onToggleApplied={onToggleApplied}
              onApply={onApply}
              titleId={titleId}
            />
          </div>
        </dialog>
      </>
    );
  }

  return (
    /* --toolbar-height is published by components/toolbar/Toolbar.tsx. */
    <div
      ref={sidePanelRef}
      className="sticky top-[calc(var(--toolbar-height,7rem)_+_0.75rem)] hidden h-[calc(100vh_-_var(--toolbar-height,7rem)_-_1.75rem)] w-1/2 min-w-[400px] lg:block"
    >
      <JobDetailPanel
        job={job}
        detail={detail}
        isLoading={isLoading}
        error={error}
        isUnavailable={isUnavailable}
        onRetry={onRetry}
        onClose={handleClose}
        isApplied={isApplied}
        isAppliedPending={isAppliedPending}
        onToggleApplied={onToggleApplied}
        onApply={onApply}
        titleId={titleId}
      />
    </div>
  );
}
