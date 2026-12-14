import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render } from '@testing-library/react';

const nav = vi.hoisted(() => ({ pathname: '/' }));
vi.mock('next/navigation', () => ({ usePathname: () => nav.pathname }));
vi.mock('next/script', () => ({
  default: (props: { id: string }) => <span data-testid={props.id} />,
}));

import { AdSenseScript, isAdFreePath } from '@/components/common/AdSenseScript';

afterEach(() => {
  cleanup();
  delete window.adsbygoogle;
});

describe('isAdFreePath', () => {
  it.each([
    ['/settings', true],
    ['/profile', true],
    ['/profile/x', true],
    ['/profiles', false],
    ['/', false],
    ['/jobs/1', false],
  ])('%s -> %s', (path, expected) => {
    expect(isAdFreePath(path)).toBe(expected);
  });
});

describe('AdSenseScript', () => {
  it('loads the script and allows ad requests on public pages', () => {
    nav.pathname = '/jobs/1';
    const { queryByTestId } = render(<AdSenseScript />);
    expect(queryByTestId('adsbygoogle-init')).not.toBeNull();
    expect(window.adsbygoogle?.pauseAdRequests).toBe(0);
  });

  it('pauses ad requests on account pages reached client-side', () => {
    nav.pathname = '/jobs/1';
    const view = render(<AdSenseScript />);
    nav.pathname = '/profile';
    view.rerender(<AdSenseScript />);
    expect(view.queryByTestId('adsbygoogle-init')).toBeNull();
    expect(window.adsbygoogle?.pauseAdRequests).toBe(1);
  });

  it('pauses ad requests when the public layout unmounts (e.g. navigating to /admin)', () => {
    nav.pathname = '/';
    const view = render(<AdSenseScript />);
    view.unmount();
    expect(window.adsbygoogle?.pauseAdRequests).toBe(1);
  });
});
