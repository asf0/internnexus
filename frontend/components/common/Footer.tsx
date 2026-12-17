import Link from 'next/link';
import { ArrowUpRight } from 'lucide-react';
import { GitHubBrandIcon, LinkedInBrandIcon } from './BrandIcons';

interface FooterLink {
  readonly label: string;
  readonly href: string;
  readonly external?: boolean;
}

interface FooterColumn {
  readonly id: string;
  readonly heading: string;
  readonly links: readonly FooterLink[];
}

const REPO_URL = 'https://github.com/asf0/internnexus';

const COLUMNS: readonly FooterColumn[] = [
  {
    id: 'footer-browse',
    heading: 'Browse',
    links: [
      { label: 'All jobs', href: '/' },
      { label: 'Internships', href: '/?job_type=internship' },
      { label: 'Remote roles', href: '/?work_mode=remote' },
      { label: 'Companies', href: '/companies' },
      { label: 'Categories', href: '/categories' },
    ],
  },
  {
    id: 'footer-project',
    heading: 'Project',
    links: [
      { label: 'About', href: '/about' },
      { label: 'Report an issue', href: `${REPO_URL}/issues`, external: true },
      { label: 'Source code', href: REPO_URL, external: true },
    ],
  },
  {
    id: 'footer-legal',
    heading: 'Legal',
    links: [
      { label: 'Privacy Policy', href: '/privacy' },
      { label: 'Terms of Service', href: '/terms' },
    ],
  },
];

const SOCIAL_LINKS = [
  {
    label: 'asf0 on GitHub (opens in a new tab)',
    href: 'https://github.com/asf0',
    icon: GitHubBrandIcon,
  },
  {
    label: 'asf0 on LinkedIn (opens in a new tab)',
    href: 'https://linkedin.com/in/ataidesantos',
    icon: LinkedInBrandIcon,
  },
];

const linkClassName =
  'text-foreground-secondary hover:text-foreground focus-visible:ring-focus-ring inline-flex items-center gap-1 rounded-sm text-sm transition-colors focus-visible:ring-2 focus-visible:outline-none';

function FooterNavLink({ link }: { readonly link: FooterLink }) {
  if (link.external) {
    return (
      <a href={link.href} target="_blank" rel="noopener noreferrer" className={linkClassName}>
        {link.label}
        <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" />
        <span className="sr-only">(opens in a new tab)</span>
      </a>
    );
  }
  return (
    <Link href={link.href} className={linkClassName}>
      {link.label}
    </Link>
  );
}

export default function Footer() {
  const currentYear = new Date().getFullYear();

  return (
    <footer className="border-border bg-surface mt-16 border-t">
      <div className="mx-auto w-full max-w-(--breakpoint-2xl) px-4 py-12 sm:px-6 lg:px-8">
        <div className="grid grid-cols-2 gap-x-6 gap-y-10 md:grid-cols-[minmax(0,2fr)_repeat(3,minmax(0,1fr))]">
          <div className="col-span-2 md:col-span-1">
            <Link
              href="/"
              className="text-foreground focus-visible:ring-focus-ring rounded-sm text-lg font-bold tracking-tight focus-visible:ring-2 focus-visible:outline-none"
            >
              InternNexus
            </Link>
            <p className="text-foreground-secondary mt-3 max-w-xs text-sm leading-6">
              Internships and entry-level roles, pulled straight from company career sites and
              searchable in one place.
            </p>
            <ul className="mt-5 flex gap-2">
              {SOCIAL_LINKS.map((social) => (
                <li key={social.href}>
                  <a
                    href={social.href}
                    target="_blank"
                    rel="noopener noreferrer"
                    aria-label={social.label}
                    title={social.label}
                    className="border-border text-foreground-secondary hover:bg-surface-subtle hover:text-foreground focus-visible:ring-focus-ring flex h-9 w-9 items-center justify-center rounded-lg border transition-colors focus-visible:ring-2 focus-visible:outline-none"
                  >
                    <social.icon className="h-4 w-4" />
                  </a>
                </li>
              ))}
            </ul>
          </div>

          {COLUMNS.map((column) => (
            <nav key={column.id} aria-labelledby={column.id}>
              <h2 id={column.id} className="text-foreground text-sm font-semibold">
                {column.heading}
              </h2>
              <ul className="mt-4 space-y-3">
                {column.links.map((link) => (
                  <li key={link.href}>
                    <FooterNavLink link={link} />
                  </li>
                ))}
              </ul>
            </nav>
          ))}
        </div>

        <div className="border-border text-foreground-muted mt-12 flex flex-col gap-2 border-t pt-6 text-xs sm:flex-row sm:items-center sm:justify-between">
          <p>© {currentYear} InternNexus. Built and maintained by asf0.</p>
          <p>Not an employer or recruiter. Always confirm details on the employer’s site.</p>
        </div>
      </div>
    </footer>
  );
}
