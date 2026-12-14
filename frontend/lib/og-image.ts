import 'server-only';
import type { Metadata } from 'next';
import { BASE_URL } from '@/lib/config';
import { normalizeOgText, OG_TEXT_MAX, signOgText } from '@/lib/og-signature';
import { OG_IMAGE_ALT, OG_IMAGE_HEIGHT, OG_IMAGE_WIDTH } from '@/lib/seo';

export { OG_TEXT_MAX };

/**
 * Open Graph/Twitter `images` entry for a page-specific card rendered by
 * `/og?title=…&subtitle=…`. Same shape as `siteOpenGraphImage()`. Both texts
 * are optional; without a title, the URL is the plain `/og`. Text is signed
 * (HMAC keyed from AUTH_SECRET) because `/og` only renders signed text; if
 * AUTH_SECRET is unset the URL is the plain `/og`.
 */
export function pageOpenGraphImage(opts: {
  title?: string | null;
  subtitle?: string | null;
}): NonNullable<NonNullable<Metadata['openGraph']>['images']> {
  const params = new URLSearchParams();
  const title = normalizeOgText(opts.title);
  const subtitle = normalizeOgText(opts.subtitle);
  const sig = signOgText(title, subtitle);
  // `/og` renders a subtitle only under a title; without one, use the plain card.
  if (sig && title) {
    params.set('title', title);
    if (subtitle) params.set('subtitle', subtitle);
    params.set('sig', sig);
  }
  const query = params.toString();
  return [
    {
      url: `${BASE_URL}/og${query ? `?${query}` : ''}`,
      width: OG_IMAGE_WIDTH,
      height: OG_IMAGE_HEIGHT,
      alt: title ? `${title}${subtitle ? ` — ${subtitle}` : ''}` : OG_IMAGE_ALT,
    },
  ];
}
