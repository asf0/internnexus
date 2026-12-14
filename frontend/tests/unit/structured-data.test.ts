import { describe, expect, it } from 'vitest';
import { breadcrumbListJsonLd } from '@/lib/structured-data';
import { normalizeBaseUrl } from '@/lib/config';

describe('breadcrumbListJsonLd', () => {
  it('numbers items from 1 and omits item for entries without a url', () => {
    expect(
      breadcrumbListJsonLd([
        { name: 'Jobs', url: 'https://example.com' },
        { name: 'Acme', url: 'https://example.com/companies/acme' },
        { name: 'Engineer' },
      ])
    ).toEqual({
      '@context': 'https://schema.org',
      '@type': 'BreadcrumbList',
      itemListElement: [
        { '@type': 'ListItem', position: 1, name: 'Jobs', item: 'https://example.com' },
        {
          '@type': 'ListItem',
          position: 2,
          name: 'Acme',
          item: 'https://example.com/companies/acme',
        },
        { '@type': 'ListItem', position: 3, name: 'Engineer' },
      ],
    });
  });
});

describe('normalizeBaseUrl', () => {
  it.each([
    ['https://jobfinder.asf0.dev/', 'https://jobfinder.asf0.dev'],
    ['https://jobfinder.asf0.dev//', 'https://jobfinder.asf0.dev'],
    ['https://jobfinder.asf0.dev', 'https://jobfinder.asf0.dev'],
    [' http://localhost:3000/ ', 'http://localhost:3000'],
  ])('%s -> %s', (input, expected) => {
    expect(normalizeBaseUrl(input)).toBe(expected);
  });
});
