import Link from 'next/link';
import type { HubSection } from '@/lib/hub-content';

interface HubSectionsProps {
  section: HubSection;
  relatedHeading: string;
  relatedHref: (value: string) => string;
}

/** Related-hub links and a plain-HTML FAQ (no FAQPage markup by design). */
export function HubSections({ section, relatedHeading, relatedHref }: Readonly<HubSectionsProps>) {
  return (
    <>
      {section.related.length > 0 && (
        <section aria-labelledby="hub-related" className="space-y-3">
          <h2 id="hub-related" className="text-foreground text-xl font-semibold">
            {relatedHeading}
          </h2>
          <ul className="flex flex-wrap gap-2">
            {section.related.map((item) => (
              <li key={item.value}>
                <Link
                  href={relatedHref(item.value)}
                  className="border-border bg-surface hover:bg-surface-subtle text-foreground-secondary rounded-full border px-3 py-1 text-sm transition-colors"
                >
                  {item.label}
                  {item.count !== null ? ` (${item.count})` : ''}
                </Link>
              </li>
            ))}
          </ul>
        </section>
      )}
      {section.faq.length > 0 && (
        <section aria-labelledby="hub-faq" className="space-y-3">
          <h2 id="hub-faq" className="text-foreground text-xl font-semibold">
            Frequently asked questions
          </h2>
          <dl className="space-y-4">
            {section.faq.map((item) => (
              <div key={item.question}>
                <dt className="text-foreground font-medium">{item.question}</dt>
                <dd className="text-foreground-secondary text-sm">{item.answer}</dd>
              </div>
            ))}
          </dl>
        </section>
      )}
    </>
  );
}
