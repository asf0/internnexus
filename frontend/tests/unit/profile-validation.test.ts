import { describe, expect, it } from 'vitest';
import { userProfileSchema } from '@/lib/validation';

describe('userProfileSchema', () => {
  it('normalizes empty optional fields to null', () => {
    const result = userProfileSchema.parse({ name: '  ', linkedin_url: '', portfolio_url: '' });
    expect(result).toEqual(
      expect.objectContaining({ name: null, linkedin_url: null, portfolio_url: null })
    );
  });

  it.each([
    'javascript:alert(1)',
    'https://user:password@example.com',
    'ftp://example.com/profile',
  ])('rejects unsafe portfolio URL %s', (portfolio_url) => {
    expect(userProfileSchema.safeParse({ portfolio_url }).success).toBe(false);
  });

  it('requires a LinkedIn hostname for LinkedIn URLs', () => {
    expect(
      userProfileSchema.safeParse({ linkedin_url: 'https://example.com/in/person' }).success
    ).toBe(false);
    expect(
      userProfileSchema.safeParse({ linkedin_url: 'https://www.linkedin.com/in/person' }).success
    ).toBe(true);
  });

  it.each(['not-a-url', 'linkedin.com/in/alice'])(
    'returns a validation failure instead of throwing for malformed linkedin_url %s',
    (linkedin_url) => {
      const result = userProfileSchema.safeParse({ linkedin_url });
      expect(result.success).toBe(false);
    }
  );

  it('limits phone numbers to 32 characters', () => {
    expect(userProfileSchema.safeParse({ phone: '1'.repeat(32) }).success).toBe(true);
    expect(userProfileSchema.safeParse({ phone: '1'.repeat(33) }).success).toBe(false);
  });
});
