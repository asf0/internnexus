import { describe, expect, it } from 'vitest';
import { hasActiveHomeFilters, homeMetadata, hubMetadata } from '@/lib/seo';

const BASE_URL = 'https://example.com';

describe('homepage indexability', () => {
  it('treats the clean homepage as unfiltered', () => {
    expect(hasActiveHomeFilters({})).toBe(false);
    expect(hasActiveHomeFilters({ page: '1' })).toBe(false);
    expect(hasActiveHomeFilters({ auth: 'required' })).toBe(false);
    expect(hasActiveHomeFilters({ callbackUrl: '/settings' })).toBe(false);
  });

  it('detects every filter parameter', () => {
    for (const key of [
      'search',
      'company',
      'location',
      'category',
      'job_type',
      'work_mode',
      'posted_within',
      'saved_only',
      'matched',
    ]) {
      expect(hasActiveHomeFilters({ [key]: 'x' })).toBe(true);
    }
  });

  it('detects pages beyond the first', () => {
    expect(hasActiveHomeFilters({ page: '2' })).toBe(true);
    expect(hasActiveHomeFilters({ page: 'abc' })).toBe(false);
  });

  it('canonicalises the clean homepage and leaves it indexable', () => {
    const metadata = homeMetadata({}, BASE_URL);
    expect(metadata.alternates?.canonical).toBe(BASE_URL);
    expect(metadata.robots).toBeUndefined();
  });

  it('noindexes filtered views without a conflicting canonical', () => {
    const metadata = homeMetadata({ company: 'google', page: '3' }, BASE_URL);
    expect(metadata.alternates).toBeUndefined();
    expect(metadata.robots).toEqual({ index: false, follow: true });
  });
});

describe('hubMetadata', () => {
  const args = ['Acme internships', 'Openings at Acme.'] as const;

  it('page 1 is the clean, indexable canonical', () => {
    const m = hubMetadata('/companies/acme', 1, ...args);
    expect(m.alternates?.canonical).toMatch(/\/companies\/acme$/);
    expect(m.title).toBe('Acme internships');
    expect(m.robots).toBeUndefined();
  });

  it('page N is self-canonical, indexable and has a unique title', () => {
    const m = hubMetadata('/companies/acme', 3, ...args);
    expect(m.alternates?.canonical).toMatch(/\/companies\/acme\?page=3$/);
    expect(m.title).toBe('Acme internships \u2013 Page 3');
    expect(m.robots).toBeUndefined();
  });
});
