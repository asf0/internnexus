import type { Metadata } from 'next';
import { AboutContent } from '@/components/legal/AboutContent';
import { InfoPageLayout } from '@/components/legal/InfoPageLayout';
import { BASE_URL } from '@/lib/config';
import { siteOpenGraphImage } from '@/lib/seo';

export const metadata: Metadata = {
  title: 'About',
  description: 'Learn how InternNexus helps people discover and organize job opportunities.',
  alternates: {
    canonical: `${BASE_URL}/about`,
  },
  openGraph: {
    title: 'About InternNexus',
    description: 'Learn how InternNexus helps people discover and organize job opportunities.',
    url: `${BASE_URL}/about`,
    images: siteOpenGraphImage(),
  },
  twitter: {
    card: 'summary_large_image',
    title: 'About InternNexus',
    description: 'Learn how InternNexus helps people discover and organize job opportunities.',
    images: siteOpenGraphImage(),
  },
};

export default function AboutPage() {
  return (
    <InfoPageLayout
      current="about"
      title="About InternNexus"
      description="How InternNexus works, and who runs it."
    >
      <AboutContent />
    </InfoPageLayout>
  );
}
