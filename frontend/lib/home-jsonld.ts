/** JSON-LD for the clean homepage: WebSite with sitelinks search box, and Organization. */

import { BASE_URL } from '@/lib/config';
import { SITE_NAME } from '@/lib/seo';

/** `search` is the homepage's real query parameter (see HOME_FILTER_PARAMS). */
export function homeJsonLd(baseUrl: string = BASE_URL) {
  return [
    {
      '@context': 'https://schema.org',
      '@type': 'WebSite',
      name: SITE_NAME,
      url: baseUrl,
      potentialAction: {
        '@type': 'SearchAction',
        target: { '@type': 'EntryPoint', urlTemplate: `${baseUrl}/?search={search_term_string}` },
        'query-input': 'required name=search_term_string',
      },
    },
    {
      '@context': 'https://schema.org',
      '@type': 'Organization',
      name: SITE_NAME,
      url: baseUrl,
      logo: `${baseUrl}/icon/512`,
    },
  ];
}
