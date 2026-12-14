/**
 * Shared schema.org builders for the JSON-LD blocks on public pages.
 * Render the result with `toSafeJsonLd` from `@/lib/security/jsonld`.
 */

export interface BreadcrumbItem {
  readonly name: string;
  /** Absolute URL. Omit on the last item (the current page) if preferred. */
  readonly url?: string;
}

/**
 * A `BreadcrumbList` matching the visible breadcrumb trail. Google uses it
 * to show the trail in place of the raw URL in search results.
 */
export function breadcrumbListJsonLd(items: readonly BreadcrumbItem[]) {
  return {
    '@context': 'https://schema.org',
    '@type': 'BreadcrumbList',
    itemListElement: items.map((item, index) => ({
      '@type': 'ListItem',
      position: index + 1,
      name: item.name,
      ...(item.url ? { item: item.url } : {}),
    })),
  };
}
