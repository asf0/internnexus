import 'server-only';
import { createHmac, timingSafeEqual } from 'node:crypto';
import { truncateAtWord } from '@/lib/meta-description';

/** Max characters honoured by `/og` for each text param. */
export const OG_TEXT_MAX = 120;

const SIG_HEX_LENGTH = 32; // 16 bytes
const SIG_PATTERN = /^[0-9a-f]{32}$/;
const LONE_SURROGATE = /[\uD800-\uDBFF](?![\uDC00-\uDFFF])|(?<![\uD800-\uDBFF])[\uDC00-\uDFFF]/g;

/**
 * Whitespace-collapse, trim and clamp (at a word boundary, with an ellipsis).
 * Empty input is `undefined`. Idempotent, so the route can re-apply it to a
 * URL produced by `pageOpenGraphImage` and verify the same canonical text.
 */
export function normalizeOgText(value: string | null | undefined): string | undefined {
  // A lone surrogate becomes U+FFFD in the URL round trip; do it up front
  // (String#toWellFormed equivalent) so the signature still verifies.
  const collapsed = value?.replace(LONE_SURROGATE, '\uFFFD').replace(/\s+/g, ' ').trim();
  return collapsed ? truncateAtWord(collapsed, OG_TEXT_MAX) : undefined;
}

function signingKey(secret: string): Buffer {
  return createHmac('sha256', secret).update('og-image-v1').digest();
}

/** Signature over already-normalised title/subtitle, or undefined when AUTH_SECRET is unset. */
export function signOgText(
  title: string | undefined,
  subtitle: string | undefined,
  secret: string | undefined = process.env.AUTH_SECRET
): string | undefined {
  if (!secret) return undefined;
  const canonical = JSON.stringify([title ?? '', subtitle ?? '']);
  return createHmac('sha256', signingKey(secret))
    .update(canonical)
    .digest('hex')
    .slice(0, SIG_HEX_LENGTH);
}

export function verifyOgText(
  title: string | undefined,
  subtitle: string | undefined,
  sig: string | null | undefined,
  secret: string | undefined = process.env.AUTH_SECRET
): boolean {
  // Validate the shape before comparing: timingSafeEqual throws on buffers of
  // different byte lengths, and 32 non-ASCII characters are more than 32 bytes.
  if (!sig || !SIG_PATTERN.test(sig)) return false;
  const expected = signOgText(title, subtitle, secret);
  if (!expected) return false;
  return timingSafeEqual(Buffer.from(sig, 'hex'), Buffer.from(expected, 'hex'));
}

/**
 * Text `/og` is allowed to render for these query params: the normalised
 * title/subtitle only when the signature verifies, otherwise nothing (default card).
 */
export function resolveOgText(searchParams: URLSearchParams): {
  title?: string;
  subtitle?: string;
} {
  const title = normalizeOgText(searchParams.get('title'));
  const subtitle = normalizeOgText(searchParams.get('subtitle'));
  // The card shows a subtitle only under a title, so a title is required.
  if (!title) return {};
  if (!verifyOgText(title, subtitle, searchParams.get('sig'))) return {};
  return { title, subtitle };
}
