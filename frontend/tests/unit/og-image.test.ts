import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { pageOpenGraphImage, OG_TEXT_MAX } from '@/lib/og-image';
import { resolveOgText } from '@/lib/og-signature';

function url(opts: Parameters<typeof pageOpenGraphImage>[0]): string {
  return (pageOpenGraphImage(opts) as { url: string }[])[0].url;
}

const original = process.env.AUTH_SECRET;
beforeEach(() => {
  process.env.AUTH_SECRET = 'test-secret-test-secret-test-secret-1234';
});
afterEach(() => {
  if (original === undefined) delete process.env.AUTH_SECRET;
  else process.env.AUTH_SECRET = original;
});

describe('pageOpenGraphImage', () => {
  it('encodes and signs title and subtitle', () => {
    const u = new URL(url({ title: 'R&D Intern', subtitle: 'Acme · Berlin' }));
    expect(u.pathname).toBe('/og');
    expect(u.searchParams.get('title')).toBe('R&D Intern');
    expect(u.searchParams.get('subtitle')).toBe('Acme · Berlin');
    expect(u.searchParams.get('sig')).toMatch(/^[0-9a-f]{32}$/);
    expect(resolveOgText(u.searchParams)).toEqual({
      title: 'R&D Intern',
      subtitle: 'Acme · Berlin',
    });
  });
  it('is plain /og without text, and clamps length at a word boundary', () => {
    expect(url({})).toMatch(/\/og$/);
    const u = new URL(url({ title: 'x'.repeat(500) }));
    expect(u.searchParams.get('title')).toHaveLength(OG_TEXT_MAX);
    const words = new URL(url({ title: 'word '.repeat(60) })).searchParams.get('title')!;
    expect(words.length).toBeLessThanOrEqual(OG_TEXT_MAX);
    expect(words.endsWith('word…')).toBe(true);
    expect(resolveOgText(new URL(url({ title: 'word '.repeat(60) })).searchParams).title).toBe(
      words
    );
  });
  it('returns plain /og when AUTH_SECRET is unset', () => {
    delete process.env.AUTH_SECRET;
    expect(url({ title: 'Hello' })).toMatch(/\/og$/);
  });
});
