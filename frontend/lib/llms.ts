import { SITE_DESCRIPTION, SITE_NAME } from './seo';

export interface LlmsTxtOptions {
  readonly baseUrl: string;
  readonly mcpEndpoint: string;
}

function stripTrailingSlash(value: string): string {
  return value.trim().replace(/\/+$/, '');
}

/**
 * Render the `/llms.txt` directory document (https://llmstxt.org/) so AI
 * agents and search crawlers can discover InternNexus's public routes,
 * sitemaps, and Streamable HTTP MCP server.
 */
export function buildLlmsTxt({ baseUrl, mcpEndpoint }: LlmsTxtOptions): string {
  const origin = stripTrailingSlash(baseUrl);
  const endpoint = stripTrailingSlash(mcpEndpoint);

  return `# ${SITE_NAME}

> ${SITE_DESCRIPTION}

InternNexus aggregates active internships and entry-level roles directly from company career sites. Public job listings, company hubs, and category pages are openly indexable without authentication. AI agents acting on behalf of a signed-in user can also connect to the InternNexus MCP server to search jobs and manage saved/applied status.

## Main Pages

- [Job Search](${origin}/): Search active internships and entry-level roles by keyword, company, location, category, job type, work mode, and posting recency.
- [Companies](${origin}/companies): Directory of hiring companies, each linking to a company hub at \`${origin}/companies/{slug}\`.
- [Categories](${origin}/categories): Directory of job categories, each linking to a category hub at \`${origin}/categories/{slug}\`.
- [About](${origin}/about): Overview of how InternNexus collects and maintains listings.

## Sitemaps & Structured Data

- [Sitemap Index](${origin}/sitemap.xml): XML sitemap index (also at \`${origin}/sitemap-index.xml\`) listing the static/hub sitemap (\`${origin}/sitemap/hubs.xml\`) and chunked active job sitemaps (\`${origin}/sitemap/0.xml\`, \`${origin}/sitemap/1.xml\`, ...).
- [Robots Policy](${origin}/robots.txt): Crawler rules and complete list of sitemap URLs.
- Individual job detail pages live at \`${origin}/jobs/{uuid}\` and embed \`schema.org/JobPosting\` JSON-LD.
- Public pages support Markdown content negotiation: send \`Accept: text/markdown\` to receive a clean Markdown representation instead of HTML.

## MCP Server (For AI Agents)

- Endpoint: \`${endpoint}\` (Streamable HTTP)
- Authentication: \`Authorization: Bearer <API_KEY>\` — users create and revoke scoped MCP API keys at \`${origin}/settings\`.
- Permissions: Scoped to searching active jobs and reading/updating saved and applied state; keys cannot access user profiles, resumes, passwords, or admin routes.
- Tools:
  - \`search_jobs\`: Search active jobs with compact paginated results (defaults to last 120 days, up to 50 per page; pipe-separate multiple values in \`company\`, \`location\`, \`category\`, \`job_type\`, and \`work_mode\`).
  - \`get_job\`: Retrieve full job details and description by UUID.
  - \`list_saved_jobs\`, \`save_job\`, \`unsave_job\`: View and manage saved jobs.
  - \`list_applied_jobs\`, \`unmark_applied\`: View and manage applied markers.
  - \`get_application_link\`, \`apply_to_job\`: Retrieve the tracked employer application URL (neither submits external application forms).

## Optional

- [Privacy Policy](${origin}/privacy): Privacy and data handling policy.
- [Terms of Service](${origin}/terms): Terms of use.
`;
}
