import './globals.css';
import type { Metadata, Viewport } from 'next';
import type { ReactNode } from 'react';
import { connection } from 'next/server';
import { MaintenancePreviewBanner, Providers } from '@/components/common';
import { BASE_URL } from '@/lib/config';
import { SITE_DESCRIPTION, SITE_NAME, siteOpenGraphImage } from '@/lib/seo';

export const metadata: Metadata = {
  metadataBase: new URL(BASE_URL),
  title: {
    default: 'InternNexus — Search Internships & Entry-Level Jobs',
    template: '%s | InternNexus',
  },
  description: SITE_DESCRIPTION,
  applicationName: SITE_NAME,
  authors: [{ name: 'asf0' }],
  creator: 'asf0',
  openGraph: {
    type: 'website',
    siteName: SITE_NAME,
    locale: 'en_US',
    url: BASE_URL,
    title: 'InternNexus — Search Internships & Entry-Level Jobs',
    description: SITE_DESCRIPTION,
    images: siteOpenGraphImage(),
  },
  twitter: {
    card: 'summary_large_image',
    title: 'InternNexus — Search Internships & Entry-Level Jobs',
    description: SITE_DESCRIPTION,
    images: siteOpenGraphImage(),
  },
  robots: {
    index: true,
    follow: true,
    googleBot: {
      index: true,
      follow: true,
      'max-image-preview': 'large',
      'max-snippet': -1,
      'max-video-preview': -1,
    },
  },
};

export const viewport: Viewport = {
  themeColor: '#2563eb',
  width: 'device-width',
  initialScale: 1,
};

export default async function RootLayout({ children }: Readonly<{ children: ReactNode }>) {
  // proxy.ts sends a per-request CSP nonce. Prerendered HTML has no nonce on
  // its inline scripts, so the browser blocks them and the page never
  // hydrates. Opting the whole tree (incl. the not-found page) into request
  // time rendering lets Next stamp the nonce.
  await connection();
  return (
    <html lang="en" suppressHydrationWarning={true}>
      <body className="bg-canvas text-foreground min-h-screen antialiased" suppressHydrationWarning>
        <Providers>
          <MaintenancePreviewBanner />
          {children}
        </Providers>
      </body>
    </html>
  );
}
