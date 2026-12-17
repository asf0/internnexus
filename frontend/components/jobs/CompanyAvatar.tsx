import type { CSSProperties } from 'react';

interface CompanyAvatarProps {
  readonly company: string;
  readonly className?: string;
}

/** Stable hue per company name, so a company keeps its colour across pages. */
export function companyHue(company: string): number {
  let hash = 0;
  for (const char of company) {
    hash = (hash * 31 + char.codePointAt(0)!) % 360;
  }
  return hash;
}

function companyInitial(company: string): string {
  const match = /[\p{L}\p{N}]/u.exec(company);
  return match ? match[0].toUpperCase() : '?';
}

/** Decorative initial tile; the company name is always shown next to it. */
export function CompanyAvatar({ company, className = '' }: CompanyAvatarProps) {
  return (
    <span
      aria-hidden="true"
      className={`company-avatar flex h-10 w-10 shrink-0 items-center justify-center rounded-lg text-base font-semibold ${className}`}
      style={{ '--avatar-hue': companyHue(company) } as CSSProperties}
    >
      {companyInitial(company)}
    </span>
  );
}
