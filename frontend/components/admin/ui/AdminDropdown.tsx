'use client';

import {
  ReactNode,
  useEffect,
  useRef,
  useState,
  isValidElement,
  cloneElement,
  type MouseEvent as ReactMouseEvent,
} from 'react';
import type { LucideIcon } from 'lucide-react';

export interface AdminDropdownItem {
  readonly key: string;
  readonly label: ReactNode;
  readonly icon?: LucideIcon;
  readonly disabled?: boolean;
  readonly onClick?: () => void;
}

interface AdminDropdownProps {
  readonly trigger: ReactNode;
  readonly items: AdminDropdownItem[];
  readonly menuLabel?: string;
}

interface TriggerProps {
  onClick?: (event: ReactMouseEvent) => void;
  'aria-expanded'?: boolean;
  'aria-haspopup'?: 'menu';
}

export function AdminDropdown({ trigger, items, menuLabel = 'Menu' }: AdminDropdownProps) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const handleClickOutside = (event: MouseEvent) => {
      if (ref.current && !ref.current.contains(event.target as Node)) {
        setOpen(false);
      }
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setOpen(false);
      }
    };
    document.addEventListener('mousedown', handleClickOutside);
    document.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('mousedown', handleClickOutside);
      document.removeEventListener('keydown', handleKeyDown);
    };
  }, [open]);

  const toggle = () => setOpen((prev) => !prev);
  const triggerElement = isValidElement<TriggerProps>(trigger) ? (
    cloneElement(trigger, {
      onClick: (event: ReactMouseEvent) => {
        trigger.props.onClick?.(event);
        if (!event.defaultPrevented) {
          toggle();
        }
      },
      'aria-expanded': open,
      'aria-haspopup': 'menu',
    })
  ) : (
    <button type="button" onClick={toggle} aria-expanded={open} aria-haspopup="menu">
      {trigger}
    </button>
  );

  return (
    <div ref={ref} className="relative">
      {triggerElement}
      {open && (
        <div className="border-border bg-surface absolute right-0 z-50 mt-2 w-56 overflow-hidden rounded-lg border shadow-lg">
          <ul role="menu" aria-label={menuLabel}>
            {items.map((item) => {
              const Icon = item.icon;
              return (
                <li key={item.key} role="none">
                  <button
                    type="button"
                    role="menuitem"
                    disabled={item.disabled}
                    onClick={() => {
                      item.onClick?.();
                      setOpen(false);
                    }}
                    className={`flex w-full items-center gap-2 px-4 py-2 text-left text-sm transition-colors ${
                      item.disabled
                        ? 'text-foreground-muted cursor-not-allowed opacity-50'
                        : 'text-foreground-secondary hover:bg-surface-subtle hover:text-foreground'
                    }`}
                  >
                    {Icon && <Icon className="h-4 w-4" />}
                    {item.label}
                  </button>
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </div>
  );
}
