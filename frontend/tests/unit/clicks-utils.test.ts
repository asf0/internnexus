import { describe, expect, it } from 'vitest';
import { addUtmParams } from '@/app/admin/clicks/utils';

describe('addUtmParams', () => {
  it('adds utm_source to http(s) URLs', () => {
    expect(addUtmParams('https://example.com/apply')).toBe(
      'https://example.com/apply?utm_source=internnexus'
    );
  });

  it('returns null for non-http(s) or malformed URLs', () => {
    expect(addUtmParams('javascript:alert(1)')).toBeNull();
    expect(addUtmParams('data:text/html,hi')).toBeNull();
    expect(addUtmParams('not a url')).toBeNull();
  });
});
