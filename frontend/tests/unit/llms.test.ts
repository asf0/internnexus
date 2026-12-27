import { afterEach, describe, expect, it, vi } from 'vitest';
import { GET } from '@/app/llms.txt/route';
import { buildLlmsTxt } from '@/lib/llms';

describe('buildLlmsTxt', () => {
  it('renders an llmstxt.org document with public pages, sitemaps, and MCP details', () => {
    const text = buildLlmsTxt({
      baseUrl: 'https://internnexus.example/',
      mcpEndpoint: 'https://mcp.internnexus.example/mcp/',
    });

    expect(text).toMatch(/^# InternNexus\n\n> /);
    expect(text).toContain('https://internnexus.example/companies');
    expect(text).toContain('https://internnexus.example/categories');
    expect(text).toContain('https://internnexus.example/sitemap.xml');
    expect(text).toContain('https://internnexus.example/sitemap-index.xml');
    expect(text).toContain('https://internnexus.example/robots.txt');
    expect(text).toContain('https://mcp.internnexus.example/mcp');
    expect(text).not.toContain('example//');
    expect(text).toContain('`search_jobs`');
    expect(text).toContain('`get_job`');
    expect(text).toContain('`get_application_link`');
  });
});

describe('GET /llms.txt', () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it('returns plain text with caching headers and runtime MCP_PUBLIC_URL', async () => {
    vi.stubEnv('MCP_PUBLIC_URL', 'https://mcp.jobfinder.asf0.dev');

    const response = GET();
    expect(response.status).toBe(200);
    expect(response.headers.get('Content-Type')).toBe('text/plain; charset=utf-8');
    expect(response.headers.get('Cache-Control')).toBe('public, max-age=3600, s-maxage=3600');

    const body = await response.text();
    expect(body).toContain('https://mcp.jobfinder.asf0.dev/mcp');
  });
});
