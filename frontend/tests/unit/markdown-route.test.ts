import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { NextRequest } from 'next/server';

const api = vi.hoisted(() => ({
  fetchJobs: vi.fn(),
  fetchCompanies: vi.fn(),
  fetchCategories: vi.fn(),
}));
const publicJobDetail = vi.hoisted(() => ({
  fetchPublicJobDetail: vi.fn(),
}));
const hubData = vi.hoisted(() => ({
  loadHub: vi.fn(),
}));

vi.mock('@/lib/api', () => api);
vi.mock('@/lib/public-job-detail', () => publicJobDetail);
vi.mock('@/lib/hub-data', () => hubData);

import { GET } from '@/app/md/[[...slug]]/route';

function makeRequest(pathWithQuery: string): NextRequest {
  const url = new URL(pathWithQuery, 'https://jobfinder.asf0.dev');
  return { nextUrl: url } as unknown as NextRequest;
}

beforeEach(() => {
  vi.resetAllMocks();
});

describe('GET /md/[[...slug]]', () => {
  it('renders homepage listings as text/markdown with Vary: Accept and token count', async () => {
    api.fetchJobs.mockResolvedValue({
      items: [
        {
          id: '592cd08b-1902-4518-8473-66f58d386052',
          title: 'Software Engineering Intern',
          company: 'Acme',
          location: 'Denver, CO',
          job_type: 'internship',
          work_mode: 'hybrid',
          posted_at: '2026-12-20T05:34:58.872Z',
        },
      ],
      total: 1,
      page: 1,
      page_size: 20,
    });

    const response = await GET(makeRequest('/md?company=Acme'), {
      params: Promise.resolve({ slug: undefined }),
    });

    expect(response.status).toBe(200);
    expect(response.headers.get('Content-Type')).toBe('text/markdown; charset=utf-8');
    expect(response.headers.get('Vary')).toBe('Accept');
    expect(Number(response.headers.get('x-markdown-tokens'))).toBeGreaterThan(0);

    const body = await response.text();
    expect(body).toContain('# InternNexus — Internships & Entry-Level Jobs');
    expect(body).toContain('`company=Acme`');
    expect(body).toContain('[Software Engineering Intern](');
    expect(body).toContain('Acme · Denver, CO');
  });

  it('degrades gracefully on homepage when backend fetch fails', async () => {
    api.fetchJobs.mockRejectedValue(new Error('backend down'));

    const response = await GET(makeRequest('/md'), {
      params: Promise.resolve({ slug: undefined }),
    });

    expect(response.status).toBe(200);
    expect(response.headers.get('Cache-Control')).toBe('no-store');
    expect(await response.text()).toContain('temporarily unavailable');
  });

  it('renders job detail markdown and returns 404 when missing', async () => {
    publicJobDetail.fetchPublicJobDetail.mockResolvedValueOnce({
      id: '592cd08b-1902-4518-8473-66f58d386052',
      title: 'Backend Intern',
      company: 'Acme',
      location: 'Remote',
      job_category: 'software_engineering',
      job_type: 'internship',
      work_mode: 'remote',
      posted_at: '2026-12-20T05:34:58.872Z',
      apply_url: 'https://acme.example/apply',
      description_html: '<p>Build <strong>APIs</strong>.</p>',
    });

    const ok = await GET(makeRequest('/md/jobs/592cd08b-1902-4518-8473-66f58d386052'), {
      params: Promise.resolve({ slug: ['jobs', '592cd08b-1902-4518-8473-66f58d386052'] }),
    });
    expect(ok.status).toBe(200);
    const body = await ok.text();
    expect(body).toContain('# Backend Intern');
    expect(body).toContain('Build **APIs**.');

    publicJobDetail.fetchPublicJobDetail.mockResolvedValueOnce(null);
    const missing = await GET(makeRequest('/md/jobs/missing'), {
      params: Promise.resolve({ slug: ['jobs', 'missing'] }),
    });
    expect(missing.status).toBe(404);
    expect(missing.headers.get('Vary')).toBe('Accept');
  });

  it('renders static info pages and 404s unknown routes', async () => {
    for (const page of ['about', 'privacy', 'terms']) {
      const response = await GET(makeRequest(`/md/${page}`), {
        params: Promise.resolve({ slug: [page] }),
      });
      expect(response.status).toBe(200);
      expect(response.headers.get('Content-Type')).toBe('text/markdown; charset=utf-8');
    }

    const unknown = await GET(makeRequest('/md/nope'), {
      params: Promise.resolve({ slug: ['nope'] }),
    });
    expect(unknown.status).toBe(404);
  });

  it('renders company and category directories and hubs', async () => {
    api.fetchCompanies.mockResolvedValue(['Acme']);
    api.fetchCategories.mockResolvedValue(['software_engineering']);
    hubData.loadHub.mockResolvedValue({
      list: {
        items: [
          {
            id: '592cd08b-1902-4518-8473-66f58d386052',
            title: 'SWE Intern',
            company: 'Acme',
            location: 'Denver, CO',
          },
        ],
        total: 1,
        page: 1,
        page_size: 20,
      },
      sample: [],
      locations: [],
      totalPages: 1,
    });

    const companiesRes = await GET(makeRequest('/md/companies'), {
      params: Promise.resolve({ slug: ['companies'] }),
    });
    expect(await companiesRes.text()).toContain('[Acme](');

    const companyHubRes = await GET(makeRequest('/md/companies/acme'), {
      params: Promise.resolve({ slug: ['companies', 'acme'] }),
    });
    expect(await companyHubRes.text()).toContain('# Acme — Internships & Entry-Level Jobs');

    const cleanRedirect = await GET(makeRequest('/md/companies/acme?page=1'), {
      params: Promise.resolve({ slug: ['companies', 'acme'] }),
    });
    expect(cleanRedirect.status).toBe(308);
    expect(cleanRedirect.headers.get('Vary')).toBe('Accept');

    const categoriesRes = await GET(makeRequest('/md/categories'), {
      params: Promise.resolve({ slug: ['categories'] }),
    });
    expect(await categoriesRes.text()).toContain('Software Engineering');

    const categoryHubRes = await GET(makeRequest('/md/categories/software-engineering'), {
      params: Promise.resolve({ slug: ['categories', 'software-engineering'] }),
    });
    expect(await categoryHubRes.text()).toContain('# Software Engineering Jobs');
  });
});
