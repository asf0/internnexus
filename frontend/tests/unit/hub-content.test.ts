import { describe, expect, it } from 'vitest';
import {
  buildCategoryHubSection,
  buildCompanyHubSection,
  parseHubPage,
  tally,
} from '@/lib/hub-content';
import { homeJsonLd } from '@/lib/home-jsonld';
import { APP_ICONS, iconUrl } from '@/lib/manifest-icons';
import manifest from '@/app/manifest';

const job = (company: string, cat: string | null, mode: string | null = 'remote') => ({
  company,
  job_category: cat,
  work_mode: mode,
  job_type: 'internship',
});

describe('parseHubPage', () => {
  it('handles absent, clean, valid and malformed values', () => {
    expect(parseHubPage(undefined)).toEqual({ status: 'ok', page: 1 });
    expect(parseHubPage('1')).toEqual({ status: 'clean' });
    expect(parseHubPage('3')).toEqual({ status: 'ok', page: 3 });
    for (const bad of ['0', '-2', 'abc', '2x', '', '99999', '02', '1.5']) {
      expect(parseHubPage(bad)).toEqual({ status: 'invalid' });
    }
    expect(parseHubPage(['2', '3'])).toEqual({ status: 'invalid' });
  });
});

describe('hub sections', () => {
  it('tallies by count then name', () => {
    expect(tally(['b', 'a', 'b', null])).toEqual([
      { value: 'b', count: 2 },
      { value: 'a', count: 1 },
    ]);
  });

  it('builds a company section with exact counts when the sample is complete', () => {
    const s = buildCompanyHubSection('Acme', {
      total: 3,
      sample: [
        job('Acme', 'software_engineering'),
        job('Acme', 'software_engineering'),
        job('Acme', 'design'),
      ],
      locations: [{ value: 'US', label: 'United States', count: 3, type: 'country' }],
    });
    expect(s?.intro).toContain('lists 3 openings');
    expect(s?.intro).toContain('United States');
    expect(s?.related[0]).toEqual({
      label: 'Software Engineering',
      value: 'software_engineering',
      count: 2,
    });
    expect(s?.faq.length).toBe(3);
  });

  it('omits counts for partial samples and returns null with no openings', () => {
    const s = buildCategoryHubSection('design', {
      total: 500,
      sample: [job('Acme', 'design')],
      locations: [],
    });
    expect(s?.related[0].count).toBeNull();
    expect(s?.faq.some((f) => f.question.includes('Where'))).toBe(false);
    expect(buildCategoryHubSection('design', { total: 0, sample: [], locations: [] })).toBeNull();
  });
});

describe('hub copy accuracy', () => {
  const loc = (label: string, count: number) => ({
    value: label,
    label,
    count,
    type: 'country' as const,
  });
  const many = (n: number, cat: string | null, mode: string | null) =>
    Array.from({ length: n }, () => job('Acme', cat, mode));
  const company = (total: number, sample: ReturnType<typeof many>, locations = [] as never[]) =>
    buildCompanyHubSection('Acme', { total, sample, locations })!;

  it('says "Most" only when the top locations hold over half of the openings', () => {
    const spread = ['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H', 'I', 'J'].map((l) => loc(l, 1));
    const s = company(10, many(10, 'design', 'remote'), spread as never[]);
    expect(s.intro).not.toContain('Most');
    expect(s.intro).toContain('Common locations include A, B, and C.');
    const t = company(10, many(10, 'design', 'remote'), [loc('X', 6), loc('Y', 1)] as never[]);
    expect(t.intro).toContain('Most openings are in X and Y.');
    const u = company(300, many(100, 'design', 'remote'), [loc('X', 200)] as never[]);
    expect(u.intro).toContain('Most openings are in X.');
  });

  it('uses exhaustive category wording only when every category is listed', () => {
    const cats = ['a_x', 'b_x', 'c_x', 'd_x', 'e_x'];
    const sample = cats.map((c) => job('Acme', c));
    const s = company(5, sample);
    expect(s.intro).toContain('Common areas include A X, B X, and C X.');
    expect(s.intro).not.toContain('fall in');
    expect(s.faq.at(-1)?.answer).toMatch(/^Openings include /);
    const small = company(2, [job('Acme', 'a_x'), job('Acme', 'b_x')]);
    expect(small.intro).toContain('Roles fall in A X and B X.');
    expect(small.faq.at(-1)?.answer).toMatch(/^Openings span /);
    const withNull = company(2, [job('Acme', 'a_x'), job('Acme', null)]);
    expect(withNull.intro).toContain('Common areas include');
    expect(company(9, [job('Acme', 'a_x')]).intro).toContain('Common areas include');
  });

  it('never lets unknown or unsampled work modes count toward a claim', () => {
    expect(company(2, many(2, 'd', 'remote')).intro).toContain('Roles are remote.');
    expect(company(5, [...many(1, 'd', 'remote'), ...many(4, 'd', null)]).intro).not.toMatch(
      /remote/
    );
    expect(company(300, many(100, 'd', 'remote')).intro).toContain('Many recent roles are remote.');
    expect(company(300, many(100, 'd', 'remote')).intro).not.toContain('Listed roles');
    expect(company(4, [...many(3, 'd', 'remote'), ...many(1, 'd', null)]).intro).toContain(
      'Many roles are remote.'
    );
    expect(company(2, [job('Acme', 'd', 'remote'), job('Acme', 'd', 'hybrid')]).intro).toContain(
      'Roles are a mix of hybrid and remote work.'
    );
    expect(company(4, [...many(2, 'd', 'remote'), ...many(2, 'd', 'hybrid')]).intro).toContain(
      'a mix'
    );
  });

  it('avoids redundant wording and keeps acronym casing', () => {
    expect(company(1, many(1, 'd', null)).intro).toMatch(/^Acme lists 1 opening for/);
    expect(company(1, many(1, 'd', null)).intro).not.toContain('has 1 current opening');
    const c = buildCategoryHubSection('AI/ML', {
      total: 1,
      sample: [job('Acme', 'AI/ML')],
      locations: [],
    })!;
    expect(c.intro).toContain('in AI/ML,');
    expect(c.faq[0].question).toContain('AI/ML');
    expect(c.intro).not.toContain('ai/ml');
  });
});

describe('homeJsonLd', () => {
  it('emits WebSite with SearchAction and Organization', () => {
    const [site, org] = homeJsonLd('https://example.com');
    expect(site['@type']).toBe('WebSite');
    expect(JSON.stringify(site)).toContain('https://example.com/?search={search_term_string}');
    expect(org.logo).toBe('https://example.com/icon/512');
  });
});

describe('manifest icons', () => {
  it('lists 192, 512 and a maskable 512 under /icon/', () => {
    const icons = manifest().icons ?? [];
    expect(icons.map((i) => i.sizes)).toEqual(expect.arrayContaining(['192x192', '512x512']));
    expect(icons.filter((i) => i.purpose === 'maskable')).toHaveLength(1);
    for (const i of icons) expect(i.src).toMatch(/^\/(icon\/|apple-icon)/);
    expect(APP_ICONS.map(iconUrl)).toContain('/icon/maskable');
  });
});
