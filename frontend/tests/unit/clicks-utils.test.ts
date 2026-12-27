import { describe, expect, it } from 'vitest';
import { toSafeUtmUrl } from '@/lib/apply-window';

describe('toSafeUtmUrl', () => {
  it('adds utm_source to http(s) URLs', () => {
    expect(toSafeUtmUrl('https://example.com/apply')).toBe(
      'https://example.com/apply?utm_source=internnexus'
    );
  });

  it('returns null for non-http(s) or malformed URLs', () => {
    expect(toSafeUtmUrl('javascript:alert(1)')).toBeNull();
    expect(toSafeUtmUrl('data:text/html,hi')).toBeNull();
    expect(toSafeUtmUrl('not a url')).toBeNull();
    expect(toSafeUtmUrl(null)).toBeNull();
  });
});
