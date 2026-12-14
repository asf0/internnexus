import { ReactNode } from 'react';

interface AdminCardProps {
  readonly children: ReactNode;
  readonly title?: ReactNode;
  readonly description?: ReactNode;
  readonly extra?: ReactNode;
  readonly className?: string;
  /** Drop body padding, e.g. for a table that runs edge to edge. */
  readonly flush?: boolean;
}

/**
 * A panel on the admin canvas. Panels are the only boxed level: never nest one
 * inside another, so hierarchy comes from headings and spacing, not borders.
 */
export function AdminCard({
  children,
  title,
  description,
  extra,
  className = '',
  flush = false,
}: AdminCardProps) {
  return (
    <section className={`border-border bg-surface min-w-0 rounded-lg border ${className}`}>
      {(title || extra) && (
        <header className="border-border flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-b px-5 py-3">
          <div className="min-w-0">
            {title && <h2 className="text-foreground text-base font-semibold">{title}</h2>}
            {description && <p className="text-foreground-muted text-sm">{description}</p>}
          </div>
          {extra && <div className="flex shrink-0 flex-wrap items-center gap-2">{extra}</div>}
        </header>
      )}
      <div className={flush ? '' : 'px-5 py-4'}>{children}</div>
    </section>
  );
}
