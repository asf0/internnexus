import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({
  fetchSitemapJobIds: vi.fn(),
  fetchCompanies: vi.fn(),
  fetchCategories: vi.fn(),
}));
vi.mock('../../lib/api', () => api);

import sitemap, { generateSitemaps } from '@/app/sitemap';

const ORIGINAL_PHASE = process.env.NEXT_PHASE;

beforeEach(() => {
  vi.resetAllMocks();
  delete process.env.NEXT_PHASE;
});

afterEach(() => {
  if (ORIGINAL_PHASE === undefined) delete process.env.NEXT_PHASE;
  else process.env.NEXT_PHASE = ORIGINAL_PHASE;
});

describe('generateSitemaps', () => {
  it('lists the hubs sitemap and one id per 50,000 jobs', async () => {
    api.fetchSitemapJobIds.mockResolvedValue({ items: [], total: 100001 });
    expect(await generateSitemaps()).toEqual([
      { id: 'hubs' },
      { id: '0' },
      { id: '1' },
      { id: '2' },
    ]);
  });

  it('prerenders nothing when the backend is unreachable during next build', async () => {
    process.env.NEXT_PHASE = 'phase-production-build';
    api.fetchSitemapJobIds.mockRejectedValue(new Error('ECONNREFUSED'));
    expect(await generateSitemaps()).toEqual([]);
  });

  it('fails at runtime instead of returning an empty list Next would cache as a 404', async () => {
    api.fetchSitemapJobIds.mockRejectedValue(new Error('backend down'));
    await expect(generateSitemaps()).rejects.toThrow('backend down');
  });
});

describe('hubs sitemap', () => {
  const render = () => sitemap({ id: Promise.resolve('hubs') });

  it('lists static pages and hubs', async () => {
    api.fetchSitemapJobIds.mockResolvedValue({ items: [], total: 10 });
    api.fetchCompanies.mockResolvedValue(['Acme']);
    api.fetchCategories.mockResolvedValue(['software_engineering']);
    const urls = (await render()).map((entry) => entry.url);
    expect(urls.some((url) => url.endsWith('/companies/acme'))).toBe(true);
    expect(urls.some((url) => url.includes('/categories/'))).toBe(true);
  });

  it.each([
    ['companies', [], ['software_engineering']],
    ['categories', ['Acme'], []],
  ])('throws when %s come back empty while jobs exist', async (_label, companies, categories) => {
    api.fetchSitemapJobIds.mockResolvedValue({ items: [], total: 10 });
    api.fetchCompanies.mockResolvedValue(companies);
    api.fetchCategories.mockResolvedValue(categories);
    await expect(render()).rejects.toThrow(/no companies or categories/);
  });

  it('publishes static pages alone when there are genuinely no jobs', async () => {
    api.fetchSitemapJobIds.mockResolvedValue({ items: [], total: 0 });
    api.fetchCompanies.mockResolvedValue([]);
    api.fetchCategories.mockResolvedValue([]);
    expect((await render()).length).toBeGreaterThan(0);
  });
});
