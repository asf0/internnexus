import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import {
  normalizeOgText,
  resolveOgText,
  signOgText,
  verifyOgText,
  OG_TEXT_MAX,
} from '@/lib/og-signature';

const original = process.env.AUTH_SECRET;
beforeEach(() => {
  process.env.AUTH_SECRET = 'test-secret-test-secret-test-secret-1234';
});
afterEach(() => {
  if (original === undefined) delete process.env.AUTH_SECRET;
  else process.env.AUTH_SECRET = original;
});

function params(title: string | undefined, subtitle: string | undefined, sig?: string) {
  const p = new URLSearchParams();
  if (title !== undefined) p.set('title', title);
  if (subtitle !== undefined) p.set('subtitle', subtitle);
  if (sig) p.set('sig', sig);
  return p;
}

describe('normalizeOgText', () => {
  it('collapses whitespace and trims', () => {
    expect(normalizeOgText('  a \n\t b   c ')).toBe('a b c');
  });
  it('treats empty and whitespace-only values as absent', () => {
    expect(normalizeOgText('')).toBeUndefined();
    expect(normalizeOgText('  \n ')).toBeUndefined();
    expect(normalizeOgText(null)).toBeUndefined();
  });
  it('clamps at a word boundary with an ellipsis and is idempotent', () => {
    const out = normalizeOgText('lorem ipsum '.repeat(40))!;
    expect(out.length).toBeLessThanOrEqual(OG_TEXT_MAX);
    expect(out.endsWith('…')).toBe(true);
    expect(normalizeOgText(out)).toBe(out);
  });
});

describe('resolveOgText', () => {
  it('renders signed text, normalising before verifying', () => {
    const sig = signOgText('Hello world', 'Sub')!;
    expect(resolveOgText(params('  Hello   world ', 'Sub', sig))).toEqual({
      title: 'Hello world',
      subtitle: 'Sub',
    });
  });
  it('falls back to the default card without a signature', () => {
    expect(resolveOgText(params('Evil', 'Text'))).toEqual({});
  });
  it('rejects a tampered title or subtitle', () => {
    const sig = signOgText('Hello', 'Sub')!;
    expect(resolveOgText(params('Hacked', 'Sub', sig))).toEqual({});
    expect(resolveOgText(params('Hello', 'Other', sig))).toEqual({});
    expect(resolveOgText(params('Hello', undefined, sig))).toEqual({});
  });
  it('rejects malformed signatures and a different secret', () => {
    const sig = signOgText('Hello', undefined)!;
    expect(verifyOgText('Hello', undefined, sig.slice(0, 10))).toBe(false);
    expect(verifyOgText('Hello', undefined, 'z'.repeat(32))).toBe(false);
    expect(verifyOgText('Hello', undefined, sig, 'another-secret')).toBe(false);
  });
  it('never renders text when AUTH_SECRET is unset', () => {
    const sig = signOgText('Hello', undefined)!;
    delete process.env.AUTH_SECRET;
    expect(signOgText('Hello', undefined)).toBeUndefined();
    expect(resolveOgText(params('Hello', undefined, sig))).toEqual({});
  });
  it('treats empty values as absent (plain /og)', () => {
    expect(resolveOgText(params('', ' '))).toEqual({});
  });
});

describe('og signature hardening', () => {
  it('rejects a 32-character non-hex signature without throwing', () => {
    expect(() => resolveOgText(params('Hello', 'Sub', 'é'.repeat(32)))).not.toThrow();
    expect(resolveOgText(params('Hello', 'Sub', 'é'.repeat(32)))).toEqual({});
    expect(resolveOgText(params('Hello', 'Sub', 'Z'.repeat(32)))).toEqual({});
  });

  it('never renders a subtitle without a title, even when signed', () => {
    const sig = signOgText(undefined, 'Sub')!;
    expect(resolveOgText(params(undefined, 'Sub', sig))).toEqual({});
  });

  it('verifies text that contained a lone surrogate after the URL round trip', () => {
    const lone = 'Intern \uD800';
    const title = normalizeOgText(lone);
    const sig = signOgText(title, undefined)!;
    const roundTripped = new URLSearchParams(
      new URLSearchParams({ title: title!, sig }).toString()
    );
    expect(resolveOgText(roundTripped).title).toBe(title);
  });
});
