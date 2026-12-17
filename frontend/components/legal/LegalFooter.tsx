import Link from 'next/link';

const ISSUES_URL = 'https://github.com/asf0/internnexus/issues';

interface LegalFooterProps {
  /** e.g. "December 17, 2026" */
  readonly updated: string;
  /** e.g. "Privacy questions" */
  readonly questionsLabel: string;
}

/** Effective date plus where to ask questions: the public GitHub issue tracker. */
export function LegalFooter({ updated, questionsLabel }: LegalFooterProps) {
  return (
    <div className="border-border text-foreground-muted space-y-2 border-t pt-4 text-xs">
      <div className="flex flex-col gap-1 sm:flex-row sm:items-center sm:justify-between">
        <p>Effective and last updated: {updated}</p>
        <a
          href={ISSUES_URL}
          target="_blank"
          rel="noopener noreferrer"
          className="text-foreground decoration-border hover:decoration-foreground font-medium underline underline-offset-4"
        >
          {questionsLabel}
          <span className="sr-only"> (opens in a new tab)</span>
        </a>
      </div>
      <p>
        Questions are posted on the public GitHub issue tracker, so leave out personal details such
        as your email or resume. To delete your account and the data tied to it, go to your{' '}
        <Link
          href="/profile"
          className="text-foreground decoration-border hover:decoration-foreground underline underline-offset-4"
        >
          Profile
        </Link>
        .
      </p>
    </div>
  );
}
