'use client';

import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useTransition,
  type ReactNode,
} from 'react';
import { useRouter } from 'next/navigation';

interface AdminNavigation {
  /** Change the URL (and so the server-loaded data) as a tracked transition. */
  readonly navigate: (href: string, options?: NavigateOptions) => void;
  /** Re-run the current page's server render, e.g. after a mutation. */
  readonly refresh: () => void;
  /** True while a navigate() or refresh() is still loading. */
  readonly pending: boolean;
}

const AdminNavigationContext = createContext<AdminNavigation | null>(null);

/**
 * Admin pages load their data on the server, so a filter, sort or page change
 * is a navigation. Next keeps the old page on screen until the new one is
 * ready, with no sign that anything is happening; routing those changes
 * through one transition lets tables show that they are reloading.
 */
export function AdminNavigationProvider({ children }: { readonly children: ReactNode }) {
  const router = useRouter();
  const [pending, startTransition] = useTransition();
  // navigate and refresh keep their identity while `pending` flips: callers put
  // them in effect deps (the debounced search), and a new identity on every
  // pending change would re-run those effects mid-navigation.
  const navigate = useCallback<AdminNavigation['navigate']>(
    (href, { replace = false, scroll = false } = {}) =>
      startTransition(() =>
        replace ? router.replace(href, { scroll }) : router.push(href, { scroll })
      ),
    [router]
  );
  const refresh = useCallback(() => startTransition(() => router.refresh()), [router]);
  const value = useMemo(() => ({ navigate, refresh, pending }), [navigate, refresh, pending]);
  return (
    <AdminNavigationContext.Provider value={value}>{children}</AdminNavigationContext.Provider>
  );
}

/** The admin navigation, or null outside the admin shell (e.g. in unit tests). */
export function useAdminNavigation(): AdminNavigation | null {
  return useContext(AdminNavigationContext);
}

type LinkNavigateHandler = (event: { preventDefault: () => void }) => void;
type NavigateOptions = { replace?: boolean; scroll?: boolean };

/**
 * For a next/link `onNavigate`: route a client-side link click through the
 * admin transition. Modified clicks (new tab) never reach onNavigate. Returns
 * undefined outside the admin shell, leaving the link's own navigation.
 */
export function useAdminLinkNavigate():
  ((href: string, options?: NavigateOptions) => LinkNavigateHandler) | undefined {
  const navigation = useAdminNavigation();
  if (!navigation) return undefined;
  return (href, options) => (event) => {
    event.preventDefault();
    navigation.navigate(href, options);
  };
}
