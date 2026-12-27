'use client';

import { ReactNode, useEffect, useId, useRef, useSyncExternalStore } from 'react';
import { createPortal } from 'react-dom';
import { X } from 'lucide-react';

interface ModalProps {
  readonly isOpen: boolean;
  readonly onClose: () => void;
  readonly title?: ReactNode;
  readonly children: ReactNode;
  readonly size?: 'sm' | 'md' | 'lg' | 'xl';
  readonly showCloseButton?: boolean;
}

const subscribeNever = () => () => {};

const FOCUSABLE =
  'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

let openModalCount = 0;
let previousBodyOverflow = '';

const sizeClasses = {
  sm: 'max-w-sm',
  md: 'max-w-md',
  lg: 'max-w-lg',
  xl: 'max-w-2xl',
};

export default function Modal({
  isOpen,
  onClose,
  title,
  children,
  size = 'md',
  showCloseButton = true,
}: ModalProps) {
  const titleId = useId();
  // Portal to <body>: an ancestor with a filter, transform or backdrop-filter
  // (the sticky toolbar has backdrop-blur) would otherwise become the
  // containing block of this fixed overlay and trap it inside that box.
  // Server and hydration render in place; client-only mounts portal at once.
  const canPortal = useSyncExternalStore(
    subscribeNever,
    () => true,
    () => false
  );

  const dialogRef = useRef<HTMLDialogElement>(null);

  // The overlay renders at the end of <body>, far from its trigger in the tab
  // order: move focus into it, keep Tab inside it, and give focus back on close.
  useEffect(() => {
    if (!isOpen) return;
    const trigger = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    // A child that focused itself (autoFocus) keeps the focus.
    if (!dialogRef.current?.contains(document.activeElement)) {
      dialogRef.current?.focus();
    }

    const keepTabInside = (event: KeyboardEvent) => {
      const dialog = dialogRef.current;
      if (event.key !== 'Tab' || !dialog) return;
      const focusable = [...dialog.querySelectorAll<HTMLElement>(FOCUSABLE)];
      if (focusable.length === 0) {
        event.preventDefault();
        dialog.focus();
        return;
      }
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      const active = document.activeElement;
      if (!dialog.contains(active)) {
        event.preventDefault();
        first.focus();
      } else if (event.shiftKey && (active === first || active === dialog)) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && active === last) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener('keydown', keepTabInside);
    return () => {
      document.removeEventListener('keydown', keepTabInside);
      if (trigger?.isConnected) trigger.focus();
    };
  }, [isOpen]);

  // Handle escape key
  useEffect(() => {
    const handleEscape = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && isOpen) {
        onClose();
      }
    };
    globalThis.addEventListener('keydown', handleEscape);
    return () => globalThis.removeEventListener('keydown', handleEscape);
  }, [isOpen, onClose]);

  // Prevent body scroll when modal is open without clobbering pre-existing locks.
  useEffect(() => {
    if (!isOpen) return;
    if (openModalCount === 0) {
      previousBodyOverflow = document.body.style.overflow;
    }
    openModalCount += 1;
    document.body.style.overflow = 'hidden';
    return () => {
      openModalCount = Math.max(0, openModalCount - 1);
      if (openModalCount === 0) {
        document.body.style.overflow = previousBodyOverflow;
      }
    };
  }, [isOpen]);

  if (!isOpen) return null;

  const overlay = (
    <div className="fixed inset-0 z-[100] flex items-center justify-center p-3 sm:p-4">
      {/* Backdrop */}
      <button
        type="button"
        tabIndex={-1}
        aria-hidden="true"
        className="absolute inset-0 bg-black/50 backdrop-blur-sm transition-opacity"
        onClick={onClose}
      />

      {/* Modal Card */}
      <dialog
        ref={dialogRef}
        open
        tabIndex={-1}
        aria-modal="true"
        aria-labelledby={title ? titleId : undefined}
        className={`border-border bg-surface relative mx-2 flex w-full flex-col rounded-xl border shadow-2xl focus:outline-none sm:mx-0 ${sizeClasses[size]} z-10 max-h-[92vh] sm:max-h-[80vh]`}
      >
        {/* Close Button */}
        {showCloseButton && (
          <button
            type="button"
            onClick={onClose}
            className="text-foreground-muted hover:bg-surface-subtle hover:text-foreground absolute top-4 right-4 z-20 rounded-lg p-1 transition-colors"
            aria-label="Close"
          >
            <X className="h-5 w-5" />
          </button>
        )}

        {/* Header */}
        {title && (
          <div className="border-border shrink-0 border-b px-4 pt-4 pb-3 sm:px-6 sm:pt-6 sm:pb-4">
            <h2 id={titleId} className="text-foreground text-xl font-bold sm:text-2xl">
              {title}
            </h2>
          </div>
        )}

        {/* Content */}
        <div className="text-foreground-secondary flex-1 overflow-y-auto px-4 py-3 sm:px-6 sm:py-4">
          {children}
        </div>
      </dialog>
    </div>
  );

  return canPortal ? createPortal(overlay, document.body) : overlay;
}
