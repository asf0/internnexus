'use client';

import Link from 'next/link';
import { usePathname } from 'next/navigation';

const NAV_ITEMS = [
  {
    href: '/',
    label: 'Jobs',
    matches: (path: string) => path === '/' || path.startsWith('/jobs/'),
  },
  {
    href: '/companies',
    label: 'Companies',
    matches: (path: string) => path.startsWith('/companies'),
  },
  {
    href: '/categories',
    label: 'Categories',
    matches: (path: string) => path.startsWith('/categories'),
  },
];

export function SiteNav() {
  const pathname = usePathname();

  return (
    <nav aria-label="Main" className="order-last w-full sm:order-none sm:w-auto">
      <ul className="flex items-center gap-1">
        {NAV_ITEMS.map((item) => {
          const isCurrent = item.matches(pathname);
          // 'page' only on the section's own index; deeper pages are inside it.
          const current = isCurrent ? (pathname === item.href ? 'page' : 'true') : undefined;
          return (
            <li key={item.href}>
              <Link
                href={item.href}
                aria-current={current}
                className={`focus-visible:ring-focus-ring inline-flex min-h-9 items-center rounded-lg px-3 text-sm font-medium transition-colors focus-visible:ring-2 focus-visible:outline-none ${
                  isCurrent
                    ? 'bg-surface-subtle text-foreground'
                    : 'text-foreground-secondary hover:bg-surface-subtle hover:text-foreground'
                }`}
              >
                {item.label}
              </Link>
            </li>
          );
        })}
      </ul>
    </nav>
  );
}
