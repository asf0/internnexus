import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import { SiteNav } from '@/components/common/SiteNav';

const pathname = vi.hoisted(() => ({ current: '/' }));
vi.mock('next/navigation', () => ({
  usePathname: () => pathname.current,
}));

afterEach(() => {
  cleanup();
});

describe('SiteNav', () => {
  it.each([
    ['/', 'Jobs', 'page'],
    ['/jobs/job-frontend-1', 'Jobs', 'true'],
    ['/companies', 'Companies', 'page'],
    ['/companies/acme', 'Companies', 'true'],
    ['/categories/software-engineering', 'Categories', 'true'],
  ])('on %s marks %s as current (%s)', (path, current, value) => {
    pathname.current = path;
    render(<SiteNav />);

    const nav = screen.getByRole('navigation', { name: 'Main' });
    for (const link of nav.querySelectorAll('a')) {
      if (link.textContent === current) {
        expect(link).toHaveAttribute('aria-current', value);
      } else {
        expect(link).not.toHaveAttribute('aria-current');
      }
    }
  });

  it('marks nothing current on pages outside the main sections', () => {
    pathname.current = '/about';
    render(<SiteNav />);

    for (const link of screen.getAllByRole('link')) {
      expect(link).not.toHaveAttribute('aria-current');
    }
  });
});
