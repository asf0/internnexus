import Link from 'next/link';
import type { ReactNode } from 'react';

const PAGES = [
  { key: 'about', href: '/about', label: 'About' },
  { key: 'privacy', href: '/privacy', label: 'Privacy Policy' },
  { key: 'terms', href: '/terms', label: 'Terms of Service' },
] as const;

export type InfoPageKey = (typeof PAGES)[number]['key'];

interface InfoPageLayoutProps {
  readonly current: InfoPageKey;
  readonly title: string;
  readonly description: string;
  readonly children: ReactNode;
}

/** About, Privacy and Terms: one layout, with a nav to move between them. */
export function InfoPageLayout({ current, title, description, children }: InfoPageLayoutProps) {
  return (
    <div className="mx-auto grid max-w-5xl gap-8 lg:grid-cols-[11rem_minmax(0,1fr)] lg:gap-12">
      <nav aria-label="Site information" className="lg:sticky lg:top-8 lg:self-start">
        <ul className="flex gap-1 overflow-x-auto lg:flex-col">
          {PAGES.map((page) => {
            const isCurrent = page.key === current;
            return (
              <li key={page.key} className="shrink-0">
                <Link
                  href={page.href}
                  aria-current={isCurrent ? 'page' : undefined}
                  className={`focus-visible:ring-focus-ring block rounded-lg px-3 py-2 text-sm font-medium transition-colors focus-visible:ring-2 focus-visible:outline-none focus-visible:ring-inset ${
                    isCurrent
                      ? 'bg-surface-subtle text-foreground'
                      : 'text-foreground-secondary hover:bg-surface-subtle hover:text-foreground'
                  }`}
                >
                  {page.label}
                </Link>
              </li>
            );
          })}
        </ul>
      </nav>

      <article className="max-w-3xl min-w-0">
        <header className="border-border mb-8 border-b pb-6">
          <h1 className="text-foreground text-3xl font-bold tracking-tight text-balance">
            {title}
          </h1>
          <p className="text-foreground-secondary mt-2 text-base">{description}</p>
        </header>
        {children}
      </article>
    </div>
  );
}
