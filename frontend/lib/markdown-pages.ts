import 'server-only';

import { fetchCategories, fetchCompanies, fetchJobs } from './api';
import { buildCompanyDirectory, companyDirectoryHref } from './company-directory';
import { BASE_URL } from './config';
import { JOB_TYPE_LABEL_MAP, WORK_MODE_LABEL_MAP } from './constants';
import { buildCategoryHubSection, buildCompanyHubSection, parseHubPage } from './hub-content';
import { loadHub } from './hub-data';
import { categorySlug, companySlug, fromHubSlug } from './hub-slugs';
import { htmlToMarkdown } from './markdown-negotiation';
import { fetchPublicJobDetail } from './public-job-detail';
import { parsePageParam } from './search-params';
import { SITE_DESCRIPTION, SITE_NAME } from './seo';
import { formatCategoryLabel } from './utils';
import type { JobSummary } from './types/job';

export interface MarkdownPageResult {
  readonly status: number;
  readonly markdown: string;
  readonly redirectTo?: string;
  readonly cacheControl?: string;
}

const DEFAULT_CACHE_CONTROL = 'public, max-age=0, must-revalidate';

function formatDate(iso: string | null | undefined): string | null {
  if (!iso) return null;
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return null;
  return parsed.toISOString().slice(0, 10);
}

function formatJobBullet(job: JobSummary, includeCompany = true): string {
  const details: string[] = [];
  if (includeCompany && job.company) details.push(job.company);
  if (job.location) details.push(job.location);
  if (job.job_type) details.push(JOB_TYPE_LABEL_MAP[job.job_type] || job.job_type);
  if (job.work_mode) details.push(WORK_MODE_LABEL_MAP[job.work_mode] || job.work_mode);
  const posted = formatDate(job.posted_at);
  if (posted) details.push(`Posted ${posted}`);

  const suffix = details.length > 0 ? ` — ${details.join(' · ')}` : '';
  return `- [${job.title}](${BASE_URL}/jobs/${job.id})${suffix}`;
}

function buildSearchUrl(params: Record<string, string | undefined>): string {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value) query.set(key, value);
  }
  const qs = query.toString();
  return qs ? `${BASE_URL}/?${qs}` : `${BASE_URL}/`;
}

function notFoundMarkdown(path: string, detail: string): MarkdownPageResult {
  return {
    status: 404,
    cacheControl: 'no-store',
    markdown: `# Not Found\n\n${detail}\n\n- Requested path: \`${path}\`\n- [Browse all jobs](${BASE_URL}/)\n- [Agent guide & MCP](${BASE_URL}/llms.txt)\n`,
  };
}

async function renderHomeMarkdown(searchParams: URLSearchParams): Promise<MarkdownPageResult> {
  const page = parsePageParam(searchParams.get('page') ?? undefined);
  const filters = {
    search: searchParams.get('search') || undefined,
    company: searchParams.get('company') || undefined,
    location: searchParams.get('location') || undefined,
    category: searchParams.get('category') || undefined,
    job_type: searchParams.get('job_type') || undefined,
    work_mode: searchParams.get('work_mode') || undefined,
    posted_within: searchParams.get('posted_within') || undefined,
  };

  const activeFilters = Object.entries(filters).filter(([, value]) => Boolean(value));

  const data = await fetchJobs({ page, ...filters }).catch(() => null);

  const lines: string[] = [
    `# ${SITE_NAME} — Internships & Entry-Level Jobs`,
    '',
    `> ${SITE_DESCRIPTION}`,
    '',
  ];

  if (activeFilters.length > 0) {
    lines.push(
      `Active filters: ${activeFilters.map(([key, value]) => `\`${key}=${value}\``).join(', ')}`,
      ''
    );
  }

  if (data) {
    const totalPages = Math.max(1, Math.ceil(data.total / data.page_size));
    lines.push(
      `Showing page ${data.page} of ${totalPages} (${data.total.toLocaleString('en-US')} open ${data.total === 1 ? 'role' : 'roles'}).`,
      ''
    );

    if (data.items.length > 0) {
      lines.push('## Open Roles', '');
      for (const job of data.items) {
        lines.push(formatJobBullet(job, true));
      }
      lines.push('');

      if (totalPages > 1) {
        const nav: string[] = [];
        if (data.page > 1) {
          nav.push(
            `[Previous page](${buildSearchUrl({
              ...filters,
              page: data.page - 1 > 1 ? String(data.page - 1) : undefined,
            })})`
          );
        }
        if (data.page < totalPages) {
          nav.push(`[Next page](${buildSearchUrl({ ...filters, page: String(data.page + 1) })})`);
        }
        if (nav.length > 0) lines.push(`Pagination: ${nav.join(' | ')}`, '');
      }
    } else {
      lines.push('No open roles match the current filters.', '');
    }
  } else {
    lines.push(
      'Live job listings are temporarily unavailable. Browse the directory links below or retry shortly.',
      ''
    );
  }

  lines.push(
    '## Explore',
    '',
    `- [Browse by Company](${BASE_URL}/companies)`,
    `- [Browse by Category](${BASE_URL}/categories)`,
    `- [About ${SITE_NAME}](${BASE_URL}/about)`,
    `- [Sitemap Index](${BASE_URL}/sitemap.xml)`,
    `- [AI Agent Guide & MCP Server](${BASE_URL}/llms.txt)`,
    ''
  );

  return {
    status: 200,
    cacheControl: data ? DEFAULT_CACHE_CONTROL : 'no-store',
    markdown: lines.join('\n'),
  };
}

async function renderJobDetailMarkdown(id: string): Promise<MarkdownPageResult> {
  const job = await fetchPublicJobDetail(id);
  if (!job) {
    return notFoundMarkdown(`/jobs/${id}`, 'This job listing is no longer available.');
  }

  const meta: string[] = [
    `- **Company:** [${job.company}](${BASE_URL}/companies/${companySlug(job.company)})`,
    `- **Location:** ${job.location}`,
  ];
  if (job.job_category) {
    meta.push(
      `- **Category:** [${formatCategoryLabel(job.job_category)}](${BASE_URL}/categories/${categorySlug(job.job_category)})`
    );
  }
  if (job.job_type) {
    meta.push(`- **Job Type:** ${JOB_TYPE_LABEL_MAP[job.job_type] || job.job_type}`);
  }
  if (job.work_mode) {
    meta.push(`- **Work Mode:** ${WORK_MODE_LABEL_MAP[job.work_mode] || job.work_mode}`);
  }
  const posted = formatDate(job.posted_at);
  if (posted) meta.push(`- **Posted:** ${posted}`);
  meta.push(`- **URL:** ${BASE_URL}/jobs/${job.id}`);
  if (job.apply_url) meta.push(`- **Apply:** ${job.apply_url}`);

  const description = htmlToMarkdown(job.description_html);
  const lines = [
    `# ${job.title}`,
    '',
    ...meta,
    '',
    '## Description',
    '',
    description || 'No description provided.',
    '',
  ];

  return {
    status: 200,
    cacheControl: DEFAULT_CACHE_CONTROL,
    markdown: lines.join('\n'),
  };
}

async function renderCompaniesMarkdown(searchParams: URLSearchParams): Promise<MarkdownPageResult> {
  const companies = await fetchCompanies();
  const { items, total, page, totalPages, query } = buildCompanyDirectory(companies, {
    page: searchParams.get('page') ?? undefined,
    q: searchParams.get('q') ?? undefined,
  });

  const lines: string[] = [
    `# Companies — ${SITE_NAME}`,
    '',
    companies.length === 0
      ? 'Company listings are temporarily unavailable.'
      : query
        ? `${total} ${total === 1 ? 'company matches' : 'companies match'} "${query}".`
        : `${total} companies with current internships and entry-level openings.`,
    '',
  ];

  if (items.length > 0) {
    for (const company of items) {
      lines.push(`- [${company}](${BASE_URL}/companies/${companySlug(company)})`);
    }
    lines.push('');

    if (totalPages > 1) {
      const nav: string[] = [];
      if (page > 1) nav.push(`[Previous](${BASE_URL}${companyDirectoryHref(page - 1, query)})`);
      if (page < totalPages) {
        nav.push(`[Next](${BASE_URL}${companyDirectoryHref(page + 1, query)})`);
      }
      lines.push(`Page ${page} of ${totalPages}${nav.length ? ` — ${nav.join(' | ')}` : ''}`, '');
    }
  }

  return {
    status: 200,
    cacheControl: DEFAULT_CACHE_CONTROL,
    markdown: lines.join('\n'),
  };
}

async function renderCompanyHubMarkdown(
  slug: string,
  searchParams: URLSearchParams
): Promise<MarkdownPageResult> {
  const parsed = parseHubPage(searchParams.get('page') ?? undefined);
  if (parsed.status === 'invalid') {
    return notFoundMarkdown(`/companies/${slug}`, 'Invalid page parameter.');
  }

  const company = fromHubSlug(slug, await fetchCompanies());
  if (!company) {
    return notFoundMarkdown(`/companies/${slug}`, 'Company hub not found.');
  }

  const hubPath = `/companies/${companySlug(company)}`;
  if (parsed.status === 'clean') {
    return { status: 308, markdown: '', redirectTo: `${BASE_URL}${hubPath}` };
  }

  const hub = await loadHub('company', company, parsed.page);
  if (parsed.page > hub.totalPages) {
    return notFoundMarkdown(hubPath, 'Page out of range.');
  }

  const section = buildCompanyHubSection(company, {
    total: hub.list.total,
    sample: hub.sample,
    locations: hub.locations,
  });

  const lines: string[] = [
    `# ${company} — Internships & Entry-Level Jobs`,
    '',
    `${hub.list.total} current ${hub.list.total === 1 ? 'opening' : 'openings'}.`,
    '',
  ];
  if (section?.intro) lines.push(section.intro, '');

  lines.push('## Open Roles', '');
  for (const job of hub.list.items) {
    lines.push(formatJobBullet(job, false));
  }
  lines.push('');

  if (hub.totalPages > 1) {
    const nav: string[] = [];
    if (parsed.page > 1) {
      nav.push(
        `[Previous](${BASE_URL}${parsed.page - 1 > 1 ? `${hubPath}?page=${parsed.page - 1}` : hubPath})`
      );
    }
    if (parsed.page < hub.totalPages) {
      nav.push(`[Next](${BASE_URL}${hubPath}?page=${parsed.page + 1})`);
    }
    lines.push(`Page ${parsed.page} of ${hub.totalPages} — ${nav.join(' | ')}`, '');
  }

  return {
    status: 200,
    cacheControl: DEFAULT_CACHE_CONTROL,
    markdown: lines.join('\n'),
  };
}

async function renderCategoriesMarkdown(): Promise<MarkdownPageResult> {
  const categories = await fetchCategories();
  const lines: string[] = [
    `# Job Categories — ${SITE_NAME}`,
    '',
    categories.length > 0
      ? `${categories.length} job categories with current openings.`
      : 'Category listings are temporarily unavailable.',
    '',
  ];

  for (const category of categories) {
    lines.push(
      `- [${formatCategoryLabel(category)}](${BASE_URL}/categories/${categorySlug(category)})`
    );
  }
  lines.push('');

  return {
    status: 200,
    cacheControl: DEFAULT_CACHE_CONTROL,
    markdown: lines.join('\n'),
  };
}

async function renderCategoryHubMarkdown(
  slug: string,
  searchParams: URLSearchParams
): Promise<MarkdownPageResult> {
  const parsed = parseHubPage(searchParams.get('page') ?? undefined);
  if (parsed.status === 'invalid') {
    return notFoundMarkdown(`/categories/${slug}`, 'Invalid page parameter.');
  }

  const category = fromHubSlug(slug, await fetchCategories());
  if (!category) {
    return notFoundMarkdown(`/categories/${slug}`, 'Category hub not found.');
  }

  const label = formatCategoryLabel(category);
  const hubPath = `/categories/${categorySlug(category)}`;
  if (parsed.status === 'clean') {
    return { status: 308, markdown: '', redirectTo: `${BASE_URL}${hubPath}` };
  }

  const hub = await loadHub('category', category, parsed.page);
  if (parsed.page > hub.totalPages) {
    return notFoundMarkdown(hubPath, 'Page out of range.');
  }

  const section = buildCategoryHubSection(category, {
    total: hub.list.total,
    sample: hub.sample,
    locations: hub.locations,
  });

  const lines: string[] = [
    `# ${label} Jobs — ${SITE_NAME}`,
    '',
    `${hub.list.total} current ${hub.list.total === 1 ? 'opening' : 'openings'}.`,
    '',
  ];
  if (section?.intro) lines.push(section.intro, '');

  lines.push('## Open Roles', '');
  for (const job of hub.list.items) {
    lines.push(formatJobBullet(job, true));
  }
  lines.push('');

  if (hub.totalPages > 1) {
    const nav: string[] = [];
    if (parsed.page > 1) {
      nav.push(
        `[Previous](${BASE_URL}${parsed.page - 1 > 1 ? `${hubPath}?page=${parsed.page - 1}` : hubPath})`
      );
    }
    if (parsed.page < hub.totalPages) {
      nav.push(`[Next](${BASE_URL}${hubPath}?page=${parsed.page + 1})`);
    }
    lines.push(`Page ${parsed.page} of ${hub.totalPages} — ${nav.join(' | ')}`, '');
  }

  return {
    status: 200,
    cacheControl: DEFAULT_CACHE_CONTROL,
    markdown: lines.join('\n'),
  };
}

function renderAboutMarkdown(): MarkdownPageResult {
  return {
    status: 200,
    cacheControl: DEFAULT_CACHE_CONTROL,
    markdown: `# About ${SITE_NAME}

> A focused workspace for finding internships and entry-level roles.

${SITE_NAME} brings job listings, practical search tools, and application tracking together so you can spend less time navigating career sites and more time evaluating relevant roles.

## What ${SITE_NAME} Provides

- **Unified search:** Search listings from company career sites in one place.
- **Useful filters:** Narrow results by company, location, category, work mode, and recency.
- **Resume matching:** Compare your resume with job descriptions using semantic relevance.
- **Personal workspace:** Save opportunities and keep track of roles you have applied to.

## Independent and Open Source

${SITE_NAME} is an independent discovery tool maintained by asf0. It is not an employer or recruiting agency. Always confirm role details on the employer's website.

- [GitHub Repository](https://github.com/asf0/internnexus)
- [Browse Jobs](${BASE_URL}/)
- [AI Agent Guide & MCP Server](${BASE_URL}/llms.txt)
`,
  };
}

function renderPrivacyMarkdown(): MarkdownPageResult {
  return {
    status: 200,
    cacheControl: DEFAULT_CACHE_CONTROL,
    markdown: `# Privacy Policy — ${SITE_NAME}

> ${SITE_NAME} collects the information needed to operate accounts, job-search tools, and resume matching. We do not sell your personal information.

## Information We Collect

- **Account and profile data:** Email, name, profile image, sign-in provider, and any profile details you choose to add.
- **Resume and matching data:** Uploaded file metadata, extracted resume text, and the numeric embedding used to compare your resume with jobs.
- **Job-search activity:** Saved jobs, application markers, notifications, and clicks to employer application pages.
- **Technical data:** Session information, a shortened hash derived from your IP address, browser user agent, referrer, and operational logs.

## How We Use Information

- Authenticate users, maintain sessions, and protect the service from abuse.
- Provide search, saved jobs, application tracking, and resume-based matching.
- Measure feature reliability, investigate errors, and improve service performance.
- Send in-product notices related to your account or activity.

## Cookies and Local Storage

${SITE_NAME} uses essential session cookies to keep you signed in. Match results and a match-session identifier may be stored in your browser and can be cleared via browser controls.

## When Information Is Shared

We share information only as needed to operate the service (sign-in providers, supporting infrastructure, or legal/safety requirements). Opening an employer application link takes you to the employer or ATS, whose privacy practices apply there.

## Storage, Security, and Retention

Sign-in uses GitHub or Google OAuth (no OAuth access tokens are retained), and uploaded resume text is stored encrypted. Account deletion de-identifies core account information and disconnects sign-in providers.

## Your Choices

You can edit profile details, remove an uploaded resume, or delete your account from Profile or Settings.

*Last updated: December 17, 2026.*
`,
  };
}

function renderTermsMarkdown(): MarkdownPageResult {
  return {
    status: 200,
    cacheControl: DEFAULT_CACHE_CONTROL,
    markdown: `# Terms of Service — ${SITE_NAME}

> By accessing or using ${SITE_NAME}, you agree to these terms.

## Using ${SITE_NAME}

You must be legally able to enter into these terms and provide accurate account information. ${SITE_NAME} provides job discovery, organization, and matching tools; it is not an employer, recruiter, or staffing agency.

## Job Listings and Matching

Listings come from third-party company career sites and applicant-tracking systems and may be delayed, incomplete, changed, or removed without notice. Always confirm requirements and details directly with the employer. Search rankings and resume-match scores are automated estimates for discovery only.

## Acceptable Use

You may not break the law, probe or bypass authentication/rate limits/security controls, use automation in a way that overloads or disrupts the service, or impersonate others.

## Third-Party Services & Disclaimers

${SITE_NAME} links to external employer sites and sign-in providers governed by their own terms. The service is provided "as is" and "as available" without warranties, and ${SITE_NAME} and its maintainer are not liable for third-party listings, employment decisions, or service interruptions to the extent permitted by law.

*Last updated: July 3, 2026.*
`,
  };
}

/** Dispatch a public route path to its Markdown representation. */
export async function renderMarkdownPage(
  slug: string[] | undefined,
  searchParams: URLSearchParams
): Promise<MarkdownPageResult> {
  const segments = slug ?? [];

  if (segments.length === 0) return renderHomeMarkdown(searchParams);
  if (segments.length === 1) {
    const [first] = segments;
    if (first === 'about') return renderAboutMarkdown();
    if (first === 'privacy') return renderPrivacyMarkdown();
    if (first === 'terms') return renderTermsMarkdown();
    if (first === 'companies') return renderCompaniesMarkdown(searchParams);
    if (first === 'categories') return renderCategoriesMarkdown();
  }
  if (segments.length === 2) {
    const [first, second] = segments;
    if (first === 'jobs') return renderJobDetailMarkdown(second);
    if (first === 'companies') return renderCompanyHubMarkdown(second, searchParams);
    if (first === 'categories') return renderCategoryHubMarkdown(second, searchParams);
  }

  return notFoundMarkdown(
    `/${segments.join('/')}`,
    'No Markdown representation exists for this path.'
  );
}
