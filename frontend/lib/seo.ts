/**
 * Indexability rules for the public job search homepage.
 *
 * The homepage is one route that also serves every filtered and paginated
 * view through query parameters (`?company=google&page=3`). Those variants
 * are useful to visitors but would explode into effectively infinite
 * duplicate URLs for crawlers, so only the clean first page is indexable.
 * Every other variant is marked `noindex, follow` so crawlers still traverse
 * its links.
 */

import type { Metadata } from 'next';
import { BASE_URL } from '@/lib/config';

export const SITE_NAME = 'InternNexus';
export const SITE_DESCRIPTION =
  'Search current internships and entry-level roles aggregated from company career sites. Filter by company, location, category, and work mode.';

/**
 * The generated social preview image, served from `app/og/route.tsx`.
 *
 * Referenced explicitly rather than via the `opengraph-image` file convention:
 * a page that defines its own `openGraph` (about, job detail, ...) replaces
 * the whole object, dropping a convention-derived image. An explicit entry in
 * each page's metadata is immune to that.
 */
export const OG_IMAGE_URL = `${BASE_URL}/og`;
export const OG_IMAGE_ALT = 'InternNexus — Search internships and entry-level jobs';
export const OG_IMAGE_WIDTH = 1200;
export const OG_IMAGE_HEIGHT = 630;

type OpenGraphImages = NonNullable<NonNullable<Metadata['openGraph']>['images']>;

export function siteOpenGraphImage(): OpenGraphImages {
  return [
    {
      url: OG_IMAGE_URL,
      width: OG_IMAGE_WIDTH,
      height: OG_IMAGE_HEIGHT,
      alt: OG_IMAGE_ALT,
    },
  ];
}

/** Query parameters that select a filtered or paginated subset of jobs. */
export const HOME_FILTER_PARAMS = [
  'search',
  'company',
  'location',
  'category',
  'job_type',
  'work_mode',
  'posted_within',
  'saved_only',
  'matched',
] as const;

/** `page` is handled separately: only the first page is canonical. */
const PAGE_PARAM = 'page';

/**
 * True when a request selects something other than the clean first page.
 */
export function hasActiveHomeFilters(searchParams: Record<string, string | undefined>): boolean {
  if (HOME_FILTER_PARAMS.some((key) => Boolean(searchParams[key]))) return true;

  const page = searchParams[PAGE_PARAM];
  return Boolean(page) && Number.parseInt(page as string, 10) > 1;
}

/**
 * Build the homepage metadata for a given set of search parameters.
 *
 * Filtered and paginated variants are `noindex, follow` and deliberately carry
 * NO canonical: a canonical to the clean homepage would contradict the noindex
 * (one says "consolidate into that page", the other "drop this page"). Only
 * the clean homepage declares its canonical; there `robots` is omitted so the
 * site-wide default applies.
 */
export function homeMetadata(
  searchParams: Record<string, string | undefined>,
  baseUrl: string
): Metadata {
  if (hasActiveHomeFilters(searchParams)) {
    return { robots: { index: false, follow: true } };
  }
  return { alternates: { canonical: baseUrl } };
}

/** Title/description suffix for hub pages beyond the first. */
export function hubPageSuffix(page: number): string {
  return page > 1 ? ` \u2013 Page ${page}` : '';
}

/**
 * Metadata for hub pages (company and category listings).
 *
 * Every page is indexable and self-canonical: page 1 is the clean path, page
 * N is `?page=N`. Deeper pages get a "Page N" title/description suffix so they
 * are not duplicates of page 1 in the index.
 */
export function hubMetadata(
  hubPath: string,
  page: number,
  title: string,
  description: string,
  /** Social card; pass `pageOpenGraphImage(...)` for a hub-specific one. */
  images: OpenGraphImages = siteOpenGraphImage()
): Metadata {
  const url = `${BASE_URL}${page > 1 ? `${hubPath}?page=${page}` : hubPath}`;
  const pagedTitle = `${title}${hubPageSuffix(page)}`;
  const pagedDescription = `${description}${page > 1 ? ` Page ${page}.` : ''}`;

  return {
    title: pagedTitle,
    description: pagedDescription,
    alternates: { canonical: url },
    openGraph: {
      title: pagedTitle,
      description: pagedDescription,
      url,
      images,
    },
    // Without this the root layout's Twitter card (site-wide title) applies.
    twitter: {
      card: 'summary_large_image',
      title: pagedTitle,
      description: pagedDescription,
      images,
    },
  };
}
