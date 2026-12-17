import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, render, screen, within } from '@testing-library/react';
import Footer from '@/components/common/Footer';
import { AboutContent } from '@/components/legal/AboutContent';
import { InfoPageLayout } from '@/components/legal/InfoPageLayout';
import { LegalFooter } from '@/components/legal/LegalFooter';
import { sectionId } from '@/components/legal/LegalSection';
import { PrivacyContent } from '@/components/legal/PrivacyContent';
import { TermsContent } from '@/components/legal/TermsContent';

afterEach(() => {
  cleanup();
});

describe('Footer', () => {
  it.each([
    ['Browse', 'Internships', '/?job_type=internship'],
    ['Browse', 'Companies', '/companies'],
    ['Project', 'About', '/about'],
    ['Legal', 'Privacy Policy', '/privacy'],
    ['Legal', 'Terms of Service', '/terms'],
  ])('links %s › %s to its page', (column, label, href) => {
    render(<Footer />);

    const nav = screen.getByRole('navigation', { name: column });
    expect(within(nav).getByRole('link', { name: label })).toHaveAttribute('href', href);
  });

  it('opens external links in a new tab and says so', () => {
    render(<Footer />);

    const link = screen.getByRole('link', { name: /Report an issue/ });
    expect(link).toHaveAttribute('href', 'https://github.com/asf0/internnexus/issues');
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
    expect(link).toHaveTextContent('(opens in a new tab)');
  });

  it('no longer opens legal text in a dialog', () => {
    render(<Footer />);

    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
  });
});

describe('InfoPageLayout', () => {
  it('titles the page and marks it current in the section nav', () => {
    render(
      <InfoPageLayout current="privacy" title="Privacy Policy" description="What we collect.">
        <p>body</p>
      </InfoPageLayout>
    );

    expect(screen.getByRole('heading', { level: 1, name: 'Privacy Policy' })).toBeInTheDocument();
    const nav = screen.getByRole('navigation', { name: 'Site information' });
    expect(within(nav).getByRole('link', { name: 'Privacy Policy' })).toHaveAttribute(
      'aria-current',
      'page'
    );
    expect(within(nav).getByRole('link', { name: 'About' })).not.toHaveAttribute('aria-current');
  });
});

describe('legal content', () => {
  it('describes the current product without stale inventory counts', () => {
    render(<AboutContent />);

    expect(screen.getByText('Unified search')).toBeInTheDocument();
    expect(screen.getByText('Resume matching')).toBeInTheDocument();
    expect(screen.queryByText(/15k\+/i)).not.toBeInTheDocument();
  });

  it('documents the data used by current account and matching features', () => {
    render(<PrivacyContent />);

    expect(screen.getByRole('heading', { level: 2, name: 'Information we collect' })).toBeVisible();
    expect(screen.getByText('Cookies and local storage')).toBeInTheDocument();
    expect(screen.getByText(/shortened hash derived from your IP address/i)).toBeInTheDocument();
    expect(screen.getByText(/December 17, 2026/i)).toBeInTheDocument();
    expect(screen.queryByText(/Passwords are hashed/i)).not.toBeInTheDocument();
    expect(screen.getByText(/You sign in with GitHub or Google/i)).toBeInTheDocument();
    expect(
      screen.getByText(/do not keep your GitHub or Google access tokens/i)
    ).toBeInTheDocument();
    expect(screen.getByText(/leave out personal details/i)).toBeInTheDocument();
  });

  it('explains third-party listings and automated matching limitations', () => {
    render(<TermsContent />);

    expect(
      screen.getByRole('heading', { level: 2, name: 'Job listings and matching' })
    ).toBeVisible();
    expect(screen.getByText(/automated estimates for discovery only/i)).toBeInTheDocument();
    expect(screen.getByText(/July 3, 2026/i)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Terms questions/ })).toBeInTheDocument();
  });

  it('gives each section a linkable anchor', () => {
    render(<PrivacyContent />);

    expect(sectionId('Storage, security, and retention')).toBe('storage-security-and-retention');
    expect(document.getElementById('cookies-and-local-storage')).toHaveTextContent(
      'Cookies and local storage'
    );
  });
});

describe('LegalFooter', () => {
  it('sends questions to the public tracker with a privacy warning', () => {
    render(<LegalFooter updated="December 17, 2026" questionsLabel="Privacy questions" />);

    const link = screen.getByRole('link', { name: /Privacy questions/ });
    expect(link).toHaveAttribute('href', 'https://github.com/asf0/internnexus/issues');
    expect(link).toHaveAttribute('target', '_blank');
    expect(link).toHaveAttribute('rel', 'noopener noreferrer');
    expect(link).toHaveTextContent('(opens in a new tab)');
    expect(screen.getByText(/leave out personal details/i)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Profile' })).toHaveAttribute('href', '/profile');
  });
});
