import { describe, expect, it } from 'vitest';
import { countryToIsoCode } from '@/lib/country-code';

describe('countryToIsoCode', () => {
  it('maps canonical names', () => {
    expect(countryToIsoCode('Germany')).toBe('DE');
    expect(countryToIsoCode('United States')).toBe('US');
    expect(countryToIsoCode('United Kingdom')).toBe('GB');
  });
  it('maps pipeline spellings that differ from Intl', () => {
    expect(countryToIsoCode('Turkey')).toBe('TR');
    expect(countryToIsoCode('Bosnia and Herzegovina')).toBe('BA');
    expect(countryToIsoCode('Hong Kong')).toBe('HK');
    expect(countryToIsoCode('Congo')).toBe('CG');
  });
  it('never returns obsolete codes and maps legacy names', () => {
    const expected: Record<string, string> = {
      Vietnam: 'VN',
      Zimbabwe: 'ZW',
      Vanuatu: 'VU',
      'Czech Republic': 'CZ',
      Macedonia: 'MK',
      Swaziland: 'SZ',
    };
    for (const [name, code] of Object.entries(expected)) expect(countryToIsoCode(name)).toBe(code);
    expect(countryToIsoCode('vd')).toBeUndefined();
  });
  it('accepts codes, case-insensitively', () => {
    expect(countryToIsoCode('fr')).toBe('FR');
    expect(countryToIsoCode('DE')).toBe('DE');
  });
  it('maps U.S. abbreviations', () => {
    for (const v of ['u.s', 'U.S.', 'usa', 'U.S.A.']) expect(countryToIsoCode(v)).toBe('US');
  });
  it('returns undefined for unmappable or empty values', () => {
    for (const v of ['Narnia', 'Europe', 'Remote', 'zz', 'unknown', null, undefined, '  '])
      expect(countryToIsoCode(v)).toBeUndefined();
  });
});
