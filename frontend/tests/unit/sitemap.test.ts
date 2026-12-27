import { describe, expect, it } from 'vitest';
import {
  URLS_PER_SITEMAP,
  buildStaticRoutes,
  capSitemapEntries,
  jobChunkCount,
  resolveSitemapId,
  sitemapIds,
  sitemapUrls,
} from '@/lib/sitemap';

describe('sitemap ids', () => {
  it('stays within the sitemap protocol limit of 50,000 URLs per file', () => {
    expect(URLS_PER_SITEMAP).toBeLessThanOrEqual(50000);
  });

  it.each([
    [0, 0],
    [-1, 0],
    [Number.NaN, 0],
    [1, 1],
    [50000, 1],
    [50001, 2],
    [100000, 2],
    [100001, 3],
    [245644, 5],
  ])('total %s gives %s job chunks', (total, chunks) => {
    expect(jobChunkCount(total)).toBe(chunks);
    expect(sitemapIds(total)).toEqual([
      'hubs',
      ...Array.from({ length: chunks }, (_, i) => `${i}`),
    ]);
  });

  it('always includes the hubs sitemap, even with no jobs', () => {
    expect(sitemapIds(0)).toEqual(['hubs']);
  });

  it('resolves every listed id, and nothing else', () => {
    for (const id of sitemapIds(120000)) expect(resolveSitemapId(id)).not.toBeNull();
    for (const bad of [
      '',
      'abc',
      '-1',
      '1.5',
      '1e3',
      'jobs',
      '00',
      '01',
      '000',
      '9007199254740991',
      String(Math.floor(Number.MAX_SAFE_INTEGER / URLS_PER_SITEMAP) + 1),
    ]) {
      expect(resolveSitemapId(bad)).toBeNull();
    }
  });

  it.each([0, 1, 50000, 50001, 123456, 900000])(
    'job slices are <= 50,000 and tile the range for total %s',
    (total) => {
      let covered = 0;
      for (const id of sitemapIds(total)) {
        const target = resolveSitemapId(id);
        if (target?.kind !== 'jobs') continue;
        expect(target.limit).toBeLessThanOrEqual(URLS_PER_SITEMAP);
        expect(target.offset).toBe(covered);
        covered += target.limit;
      }
      expect(covered).toBeGreaterThanOrEqual(total);
      expect(covered - total).toBeLessThan(URLS_PER_SITEMAP);
    }
  );

  it('builds URLs from the same list as the ids', () => {
    expect(sitemapUrls(120000, 'https://example.com')).toEqual([
      'https://example.com/sitemap/hubs.xml',
      'https://example.com/sitemap/0.xml',
      'https://example.com/sitemap/1.xml',
      'https://example.com/sitemap/2.xml',
    ]);
    expect(sitemapUrls(120000, 'https://example.com').map((u) => u.split('/sitemap/')[1])).toEqual(
      sitemapIds(120000).map((id) => `${id}.xml`)
    );
  });

  it('caps oversized hub sitemaps at the protocol limit', () => {
    const big = Array.from({ length: URLS_PER_SITEMAP + 10 }, (_, i) => i);
    const capped = capSitemapEntries(big);
    expect(capped).toHaveLength(URLS_PER_SITEMAP);
    expect(capped[0]).toBe(0);
    expect(capSitemapEntries([1, 2])).toEqual([1, 2]);
  });
});

describe('hub routes in the sitemap', () => {
  it('includes hub index and slug pages when facets are provided', () => {
    const routes = buildStaticRoutes('https://example.com', {
      companies: ['Acme Corp', 'Ben'],
      categories: ['software_engineering'],
    });
    const urls = routes.map((route) => route.url);
    expect(urls).toContain('https://example.com/companies');
    expect(urls).toContain('https://example.com/categories');
    expect(urls).toContain('https://example.com/companies/acme-corp');
    expect(urls).toContain('https://example.com/companies/ben');
    expect(urls).toContain('https://example.com/categories/software-engineering');
  });

  it('keeps the base static routes when no facets are provided', () => {
    const withHubs = buildStaticRoutes('https://example.com', {
      companies: ['Ben'],
      categories: [],
    });
    const withoutHubs = buildStaticRoutes('https://example.com');
    expect(withHubs.length).toBe(withoutHubs.length + 1);
  });

  it('keeps static pages ahead of hubs so a cap only drops hubs', () => {
    const now = new Date('2026-12-27T00:00:00.000Z');
    const routes = buildStaticRoutes(
      'https://example.com',
      {
        companies: ['a'],
        categories: ['b'],
      },
      now
    );
    const base = buildStaticRoutes('https://example.com', undefined, now);
    expect(routes.slice(0, base.length)).toEqual(base);
  });

  it('stamps dynamic static routes with a single shared timestamp', () => {
    const now = new Date('2026-12-27T00:00:00.000Z');
    const routes = buildStaticRoutes('https://example.com', undefined, now);
    const byUrl = new Map(routes.map((route) => [route.url, route.lastModified]));

    expect(byUrl.get('https://example.com')).toEqual(now);
    expect(byUrl.get('https://example.com/companies')).toEqual(now);
    expect(byUrl.get('https://example.com/categories')).toEqual(now);
    expect(byUrl.get('https://example.com/about')).toEqual(new Date('2026-07-03'));
    expect(byUrl.get('https://example.com/privacy')).toEqual(new Date('2026-07-03'));
    expect(byUrl.get('https://example.com/terms')).toEqual(new Date('2026-07-03'));
  });
});
