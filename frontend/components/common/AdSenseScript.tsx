'use client';

import { useEffect } from 'react';
import Script from 'next/script';
import { usePathname } from 'next/navigation';

const ADSENSE_CLIENT = process.env.NEXT_PUBLIC_ADSENSE_CLIENT ?? 'ca-pub-3648058884929802';

// Account pages carry personal data and no indexable content: no ads there.
const AD_FREE_PREFIXES = ['/settings', '/profile'];

type AdsByGoogle = unknown[] & { pauseAdRequests?: 0 | 1 };

declare global {
  interface Window {
    adsbygoogle?: AdsByGoogle;
  }
}

export function isAdFreePath(pathname: string): boolean {
  return AD_FREE_PREFIXES.some((p) => pathname === p || pathname.startsWith(`${p}/`));
}

function setAdRequestsPaused(paused: boolean): void {
  const ads: AdsByGoogle = window.adsbygoogle ?? [];
  ads.pauseAdRequests = paused ? 1 : 0;
  window.adsbygoogle = ads;
}

/**
 * Loads AdSense on public content pages only (Auto ads; there are no manual
 * slots, so no layout-shift reservation applies). No nonce: the CSP allows
 * the AdSense host directly, and not reading headers() keeps static public
 * pages static.
 *
 * A loaded adsbygoogle.js cannot be unloaded, so client-side navigation
 * (Back to /profile, a Link to /admin, ...) would carry it onto ad-free
 * pages. Ad requests are therefore paused on ad-free paths and whenever this
 * (public) layout unmounts, and resumed on public pages. The account menu
 * also links to /profile and /settings with plain <a> tags. For full
 * coverage, exclude /profile, /settings and /admin in the AdSense Auto ads
 * URL settings too.
 */
export function AdSenseScript() {
  const pathname = usePathname();
  const adFree = isAdFreePath(pathname);

  useEffect(() => {
    setAdRequestsPaused(adFree);
    return () => setAdRequestsPaused(true);
  }, [adFree]);

  if (adFree) return null;
  return (
    <Script
      id="adsbygoogle-init"
      strategy="afterInteractive"
      src={`https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client=${ADSENSE_CLIENT}`}
      crossOrigin="anonymous"
    />
  );
}
