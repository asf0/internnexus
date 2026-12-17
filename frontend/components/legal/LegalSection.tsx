import type { ReactNode } from 'react';

interface LegalSectionProps {
  readonly title: string;
  readonly children: ReactNode;
}

/** "Cookies and local storage" -> "cookies-and-local-storage", for #anchors. */
export function sectionId(title: string): string {
  return title
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-|-$/g, '');
}

export default function LegalSection({ title, children }: LegalSectionProps) {
  return (
    <section
      id={sectionId(title)}
      className="border-border scroll-mt-6 border-t pt-6 first:border-0 first:pt-0"
    >
      <h2 className="text-foreground text-base font-semibold">{title}</h2>
      <div className="text-foreground-secondary mt-2 space-y-3 text-sm leading-6">{children}</div>
    </section>
  );
}
