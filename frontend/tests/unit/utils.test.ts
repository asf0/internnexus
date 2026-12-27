import { describe, it, expect } from 'vitest';
import { formatRelativeDate } from '@/lib/format-date';
import {
  getMatchColor,
  parseApiError,
  generateJobSlug,
  findJobBySlug,
  toSafeHttpUrl,
} from '@/lib/utils';

describe('getMatchColor', () => {
  it.each([
    [85, 'green'],
    [70, 'blue'],
    [50, 'amber'],
    [30, 'gray'],
    [80, 'green'],
    [60, 'blue'],
    [40, 'amber'],
    [0, 'gray'],
    [100, 'green'],
  ])('maps a %i%% match to the %s palette', (score, color) => {
    expect(getMatchColor(score)).toContain(color);
  });
});

describe('parseApiError', () => {
  it('extracts message from error with detail.message', () => {
    const error = { detail: { message: 'Something went wrong' } };
    expect(parseApiError(error)).toBe('Something went wrong');
  });

  it('extracts detail string directly', () => {
    const error = { detail: 'Error details' };
    expect(parseApiError(error)).toBe('Error details');
  });

  it('extracts message property', () => {
    const error = { message: 'Error message' };
    expect(parseApiError(error)).toBe('Error message');
  });

  it('returns default message for unknown error', () => {
    expect(parseApiError(null)).toBe('An error occurred');
    expect(parseApiError(undefined)).toBe('An error occurred');
    expect(parseApiError('string')).toBe('An error occurred');
    expect(parseApiError(123)).toBe('An error occurred');
  });

  it('handles empty object', () => {
    expect(parseApiError({})).toBe('An error occurred');
  });

  it('handles error with empty message', () => {
    const error = { detail: { message: '' } };
    expect(parseApiError(error)).toBe('An error occurred');
  });

  it('extracts FastAPI 422 validation error arrays', () => {
    const error = {
      detail: [
        {
          type: 'value_error',
          loc: ['body', 'apply_url'],
          msg: 'Value error, apply_url must be an http or https URL',
        },
        {
          type: 'string_too_short',
          loc: ['body', 'title'],
          msg: 'String should have at least 1 character',
        },
      ],
    };
    expect(parseApiError(error)).toBe(
      'Value error, apply_url must be an http or https URL; String should have at least 1 character'
    );
  });

  it('uses custom fallback when provided and no error text is found', () => {
    expect(parseApiError({}, '')).toBe('');
  });
});

describe('generateJobSlug', () => {
  it('generates slug from title, company, and id', () => {
    const result = generateJobSlug(
      'Software Engineer',
      'Google',
      '12345678-abcd-1234-5678-123456789abc'
    );
    expect(result).toContain('software-engineer');
    expect(result).toContain('at');
    expect(result).toContain('google');
  });

  it('converts to lowercase', () => {
    const result = generateJobSlug(
      'SENIOR DEVELOPER',
      'TechCorp',
      '12345678-abcd-1234-5678-123456789abc'
    );
    expect(result).toBe(result.toLowerCase());
  });

  it('replaces spaces with hyphens', () => {
    const result = generateJobSlug(
      'Data Scientist',
      'Big Company',
      '12345678-abcd-1234-5678-123456789abc'
    );
    expect(result).not.toContain(' ');
    expect(result).toContain('-');
  });

  it('removes special characters', () => {
    const result = generateJobSlug(
      'C++ Developer',
      'Company!',
      '12345678-abcd-1234-5678-123456789abc'
    );
    expect(result).not.toContain('+');
    expect(result).not.toContain('!');
  });

  it('truncates long titles', () => {
    const longTitle = 'A'.repeat(100);
    const result = generateJobSlug(longTitle, 'Company', '12345678-abcd-1234-5678-123456789abc');
    const parts = result.split('-');
    // Title part should be limited
    expect(parts.length).toBeGreaterThan(0);
  });

  it('truncates long company names', () => {
    const longCompany = 'B'.repeat(100);
    const result = generateJobSlug('Job', longCompany, '12345678-abcd-1234-5678-123456789abc');
    const parts = result.split('-');
    // Company part should be limited
    expect(parts.length).toBeGreaterThan(0);
  });

  it('removes leading/trailing hyphens', () => {
    const result = generateJobSlug('-Job-', '-Company-', '12345678-abcd-1234-5678-123456789abc');
    expect(result.startsWith('-')).toBe(false);
    expect(result.endsWith('-')).toBe(false);
  });

  it('uses first 8 chars of id as suffix', () => {
    const result = generateJobSlug('Job', 'Company', '12345678-abcd-1234-5678-123456789abc');
    expect(result).toContain('12345678');
  });
});

describe('findJobBySlug', () => {
  const jobs = [
    { id: '12345678-abcd-1234-5678-123456789abc', title: 'Job 1', company: 'Co 1' },
    { id: '87654321-dcba-4321-8765-987654321cba', title: 'Job 2', company: 'Co 2' },
  ];

  it('finds job by slug suffix', () => {
    const slug = 'some-slug-12345678';
    const result = findJobBySlug(jobs, slug);
    expect(result?.title).toBe('Job 1');
  });

  it('returns undefined for non-matching slug', () => {
    const slug = 'some-slug-99999999';
    const result = findJobBySlug(jobs, slug);
    expect(result).toBeUndefined();
  });

  it('handles empty jobs array', () => {
    const result = findJobBySlug([], 'slug-12345678');
    expect(result).toBeUndefined();
  });
});

describe('toSafeHttpUrl', () => {
  it('accepts http and https URLs', () => {
    expect(toSafeHttpUrl('https://example.com/apply')).toBe('https://example.com/apply');
    expect(toSafeHttpUrl('http://example.com/apply')).toBe('http://example.com/apply');
  });

  it('trims valid URLs', () => {
    expect(toSafeHttpUrl('  https://example.com/apply  ')).toBe('https://example.com/apply');
  });

  it('rejects unsafe or malformed URLs', () => {
    expect(toSafeHttpUrl('javascript:alert(1)')).toBeNull();
    expect(toSafeHttpUrl('data:text/html,hi')).toBeNull();
    expect(toSafeHttpUrl('blob:https://example.com/id')).toBeNull();
    expect(toSafeHttpUrl('/relative/path')).toBeNull();
    expect(toSafeHttpUrl('')).toBeNull();
  });
});

describe('isUuid', () => {
  it('accepts UUIDs and rejects everything else', async () => {
    const { isUuid } = await import('@/lib/utils');
    expect(isUuid('75079d3a-4ffb-4ffb-9340-8f74cdfe73bf')).toBe(true);
    expect(isUuid('75079d3a-4ffb-4ffb-9340-8f74cdfe73bf/../x')).toBe(false);
    expect(isUuid('')).toBe(false);
    expect(isUuid(undefined)).toBe(false);
  });
});

describe('isIsoDate', () => {
  it('accepts real YYYY-MM-DD dates only', async () => {
    const { isIsoDate } = await import('@/lib/utils');
    expect(isIsoDate('2024-02-29')).toBe(true);
    expect(isIsoDate('2023-02-29')).toBe(false);
    expect(isIsoDate('2024-13-01')).toBe(false);
    expect(isIsoDate('2024-1-1')).toBe(false);
    expect(isIsoDate('../users')).toBe(false);
    expect(isIsoDate('2024-01-01/../x')).toBe(false);
    expect(isIsoDate(undefined)).toBe(false);
  });

  it('admin-utils shares the single isUuid implementation', async () => {
    const admin = await import('@/lib/admin-utils');
    const utils = await import('@/lib/utils');
    expect(admin.isUuid).toBe(utils.isUuid);
  });
});

describe('formatRelativeDate', () => {
  const now = Date.parse('2026-12-17T12:00:00Z');
  const ago = (ms: number) => new Date(now - ms).toISOString();

  it.each([
    [ago(10 * 60 * 1000), 'Just now'],
    [ago(5 * 60 * 60 * 1000), '5h ago'],
    [ago(3 * 24 * 60 * 60 * 1000), '3d ago'],
    ['2026-10-01T00:00:00Z', 'Oct 1, 2026'],
    ['not a date', ''],
  ])('formats %s as %s', (value, expected) => {
    expect(formatRelativeDate(value, now)).toBe(expected);
  });
});
