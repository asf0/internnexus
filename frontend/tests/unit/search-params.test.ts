import { describe, expect, it } from 'vitest';
import { buildCompanyDirectory } from '@/lib/company-directory';
import { isSafeInternalPath } from '@/lib/navigation';
import { MAX_RESUME_BYTES, resumeSizeError } from '@/lib/resume-upload';
import { formatDisplayDate } from '@/lib/format-date';
import {
  firstParam,
  normalizeSearchParams,
  parsePageParam,
  sanitizeSavedOnly,
  MAX_LIST_PAGE,
} from '@/lib/search-params';

describe('search param helpers', () => {
  it('takes the first value of repeated params', () => {
    expect(firstParam(['a', 'b'])).toBe('a');
    expect(firstParam('a')).toBe('a');
    expect(firstParam(undefined)).toBeUndefined();
    expect(normalizeSearchParams({ q: ['x', 'y'], p: undefined })).toEqual({
      q: 'x',
      p: undefined,
    });
  });

  it('clamps page numbers', () => {
    expect(parsePageParam(undefined)).toBe(1);
    expect(parsePageParam('abc')).toBe(1);
    expect(parsePageParam('-3')).toBe(1);
    expect(parsePageParam('999999999')).toBe(MAX_LIST_PAGE);
  });

  it('only forwards boolean-like saved_only values', () => {
    expect(sanitizeSavedOnly('1')).toBe('1');
    expect(sanitizeSavedOnly('true')).toBe('1');
    expect(sanitizeSavedOnly('x')).toBeUndefined();
  });

  it('company directory tolerates repeated params', () => {
    const result = buildCompanyDirectory(['Acme', 'Beta'], { q: ['ac', 'be'], page: ['1', '2'] });
    expect(result.items).toEqual(['Acme']);
  });

  it('isSafeInternalPath rejects arrays', () => {
    expect(isSafeInternalPath(['/a', '/b'])).toBe(false);
  });

  it('flags oversized resumes', () => {
    expect(resumeSizeError({ size: MAX_RESUME_BYTES })).toBeNull();
    expect(resumeSizeError({ size: MAX_RESUME_BYTES + 1 })).toMatch(/10MB/);
  });

  it('formats dates in UTC', () => {
    expect(formatDisplayDate('2026-01-01T00:30:00Z')).toBe('Jan 1, 2026');
  });
});
