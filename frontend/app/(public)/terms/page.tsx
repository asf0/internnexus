import type { Metadata } from 'next';
import { TermsContent } from '@/components/legal/TermsContent';
import { InfoPageLayout } from '@/components/legal/InfoPageLayout';
import { BASE_URL } from '@/lib/config';
import { siteOpenGraphImage } from '@/lib/seo';

export const metadata: Metadata = {
  title: 'Terms of Service',
  description: 'Terms governing the use of InternNexus.',
  alternates: {
    canonical: `${BASE_URL}/terms`,
  },
  openGraph: {
    title: 'Terms of Service | InternNexus',
    description: 'Terms governing the use of InternNexus.',
    url: `${BASE_URL}/terms`,
    images: siteOpenGraphImage(),
  },
  twitter: {
    card: 'summary_large_image',
    title: 'Terms of Service | InternNexus',
    description: 'Terms governing the use of InternNexus.',
    images: siteOpenGraphImage(),
  },
};

export default function TermsPage() {
  return (
    <InfoPageLayout
      current="terms"
      title="Terms of Service"
      description="The rules for using InternNexus."
    >
      <TermsContent />
    </InfoPageLayout>
  );
}
