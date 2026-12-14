import { describe, expect, it } from 'vitest';
import { withUtmSource } from '@/lib/apply-window';

describe('withUtmSource', () => {
  it('adds utm_source and keeps existing params, sorted by key', () => {
    expect(withUtmSource('https://example.com/apply?ref=123')).toBe(
      'https://example.com/apply?ref=123&utm_source=internnexus'
    );
  });

  it('overwrites an existing utm_source and preserves the fragment', () => {
    expect(withUtmSource('https://example.com/a?utm_source=x&b=1#frag')).toBe(
      'https://example.com/a?b=1&utm_source=internnexus#frag'
    );
  });

  it('returns unparseable input unchanged', () => {
    expect(withUtmSource('not a url')).toBe('not a url');
  });
});
