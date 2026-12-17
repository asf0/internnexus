import type { Metadata } from 'next';
import { PrivacyContent } from '@/components/legal/PrivacyContent';
import { InfoPageLayout } from '@/components/legal/InfoPageLayout';
import { BASE_URL } from '@/lib/config';
import { siteOpenGraphImage } from '@/lib/seo';

export const metadata: Metadata = {
  title: 'Privacy Policy',
  description: 'How InternNexus collects, uses, and protects information.',
  alternates: {
    canonical: `${BASE_URL}/privacy`,
  },
  openGraph: {
    title: 'Privacy Policy | InternNexus',
    description: 'How InternNexus collects, uses, and protects information.',
    url: `${BASE_URL}/privacy`,
    images: siteOpenGraphImage(),
  },
  twitter: {
    card: 'summary_large_image',
    title: 'Privacy Policy | InternNexus',
    description: 'How InternNexus collects, uses, and protects information.',
    images: siteOpenGraphImage(),
  },
};

export default function PrivacyPage() {
  return (
    <InfoPageLayout
      current="privacy"
      title="Privacy Policy"
      description="What we collect, why we collect it, and the choices you have."
    >
      <PrivacyContent />
    </InfoPageLayout>
  );
}
