'use client';

import { LucideIcon } from 'lucide-react';
import Link from 'next/link';

export interface AdminMenuItem {
  readonly key: string;
  readonly icon: LucideIcon;
  readonly label: string;
}

export interface AdminMenuSection {
  /** Omit for a section that needs no heading (e.g. the dashboard link). */
  readonly label?: string;
  readonly items: readonly AdminMenuItem[];
}

interface AdminMenuProps {
  readonly sections: readonly AdminMenuSection[];
  readonly selectedKey: string;
  /** Called after a link is followed, e.g. to close the mobile drawer. */
  readonly onNavigate?: () => void;
}

export function AdminMenu({ sections, selectedKey, onNavigate }: AdminMenuProps) {
  return (
    <nav aria-label="Admin navigation" className="px-3 py-4">
      {sections.map((section, sectionIndex) => {
        const headingId = section.label ? `admin-nav-${sectionIndex}` : undefined;
        return (
          <div key={section.label ?? sectionIndex} className={sectionIndex > 0 ? 'mt-5' : ''}>
            {section.label && (
              <h2 id={headingId} className="text-foreground-muted mb-1 px-3 text-xs font-medium">
                {section.label}
              </h2>
            )}
            <ul className="space-y-0.5" aria-labelledby={headingId}>
              {section.items.map((item) => {
                const Icon = item.icon;
                const isActive = item.key === selectedKey;
                return (
                  <li key={item.key}>
                    <Link
                      href={item.key}
                      onClick={onNavigate}
                      className={`focus-visible:ring-focus-ring flex items-center gap-3 rounded-md px-3 py-2 text-sm transition-colors focus-visible:ring-2 focus-visible:outline-none ${
                        isActive
                          ? 'bg-accent/10 text-accent-active dark:bg-selected dark:text-foreground-bright font-semibold'
                          : 'text-foreground-secondary hover:bg-surface-subtle hover:text-foreground font-medium'
                      }`}
                      aria-current={isActive ? 'page' : undefined}
                    >
                      <Icon className="h-4 w-4 shrink-0" aria-hidden="true" />
                      {item.label}
                    </Link>
                  </li>
                );
              })}
            </ul>
          </div>
        );
      })}
    </nav>
  );
}
