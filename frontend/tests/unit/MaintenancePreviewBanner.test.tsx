import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';

let pathname = '/jobs';
vi.mock('next/navigation', () => ({ usePathname: () => pathname }));

import { MaintenancePreviewBanner } from '@/components/common/MaintenancePreviewBanner';

function setCookie(value: string | null) {
  document.cookie = value
    ? `inx_maintenance_preview=${value}; path=/`
    : 'inx_maintenance_preview=; path=/; max-age=0';
}

describe('MaintenancePreviewBanner', () => {
  afterEach(() => {
    cleanup();
    setCookie(null);
    pathname = '/jobs';
  });

  it('shows when the proxy marked an admin preview', () => {
    setCookie('1');
    render(<MaintenancePreviewBanner />);
    expect(screen.getByText(/Only admins can see the site/)).toBeDefined();
  });

  it('stays hidden without the cookie', () => {
    render(<MaintenancePreviewBanner />);
    expect(screen.queryByText(/Only admins can see the site/)).toBeNull();
  });

  it('stays hidden inside the admin panel', () => {
    setCookie('1');
    pathname = '/admin/jobs';
    render(<MaintenancePreviewBanner />);
    expect(screen.queryByText(/Only admins can see the site/)).toBeNull();
  });
});
