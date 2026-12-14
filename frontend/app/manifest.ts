import type { MetadataRoute } from 'next';
import { APP_ICONS, iconUrl } from '@/lib/manifest-icons';

export default function manifest(): MetadataRoute.Manifest {
  return {
    name: 'InternNexus — Search Internships & Entry-Level Jobs',
    short_name: 'InternNexus',
    description:
      'Search current internships and entry-level roles aggregated from company career sites.',
    start_url: '/',
    display: 'standalone',
    background_color: '#0f172a',
    theme_color: '#2563eb',
    icons: [
      ...APP_ICONS.map((spec) => ({
        src: iconUrl(spec),
        sizes: `${spec.size}x${spec.size}`,
        type: 'image/png',
        ...(spec.maskable ? { purpose: 'maskable' as const } : {}),
      })),
      {
        src: '/apple-icon',
        sizes: '180x180',
        type: 'image/png',
      },
    ],
  };
}
