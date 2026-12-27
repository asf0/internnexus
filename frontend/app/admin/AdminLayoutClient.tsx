'use client';

import { useEffect, useRef, useState } from 'react';
import Link from 'next/link';
import { usePathname, useRouter } from 'next/navigation';
import { logoutUser } from '@/app/actions/auth';
import {
  LayoutDashboard,
  List,
  User,
  BarChart3,
  RefreshCw,
  LogOut,
  Bot,
  Construction,
  Server,
  KeyRound,
  ScrollText,
  Menu,
  X,
  ExternalLink,
  ChevronRight,
} from 'lucide-react';
import { Button } from '@/components/ui';
import {
  AdminAvatar,
  AdminDropdown,
  AdminMenu,
  AdminResult,
  AdminNavigationProvider,
  AdminToastProvider,
  type AdminMenuSection,
} from '@/components/admin/ui';

interface AdminLayoutClientProps {
  readonly user: {
    readonly id?: string;
    readonly name?: string | null;
    readonly email?: string | null;
    readonly image?: string | null;
  } | null;
  readonly isAdmin: boolean;
  /** Admin check failed for a reason other than missing privileges (network/5xx). */
  readonly loadFailed?: boolean;
  /** Site-wide maintenance mode is on; shows a persistent warning banner. */
  readonly maintenanceEnabled?: boolean;
  readonly children: React.ReactNode;
}

const menuSections: readonly AdminMenuSection[] = [
  { items: [{ key: '/admin', icon: LayoutDashboard, label: 'Dashboard' }] },
  {
    label: 'Content',
    items: [
      { key: '/admin/jobs', icon: List, label: 'Jobs' },
      { key: '/admin/boards', icon: Server, label: 'Boards' },
    ],
  },
  {
    label: 'People',
    items: [
      { key: '/admin/users', icon: User, label: 'Users' },
      { key: '/admin/mcp-keys', icon: KeyRound, label: 'MCP keys' },
    ],
  },
  {
    label: 'Analytics',
    items: [
      { key: '/admin/clicks', icon: BarChart3, label: 'Clicks' },
      { key: '/admin/agent-usage', icon: Bot, label: 'MCP usage' },
    ],
  },
  {
    label: 'System',
    items: [
      { key: '/admin/pipeline', icon: RefreshCw, label: 'Pipeline' },
      { key: '/admin/audit-log', icon: ScrollText, label: 'Audit log' },
      { key: '/admin/maintenance', icon: Construction, label: 'Maintenance' },
    ],
  },
];

const menuItems = menuSections.flatMap((section) => section.items);

export function getSelectedKey(pathname: string): string {
  // Longest matching prefix wins, so /admin/jobs/123 selects "Jobs", not "Dashboard".
  const match = menuItems
    .filter((item) => item.key !== '/admin')
    .find((item) => pathname === item.key || pathname.startsWith(`${item.key}/`));
  return match?.key ?? '/admin';
}

export interface Crumb {
  readonly label: string;
  readonly href?: string;
}

export function getBreadcrumbs(pathname: string): Crumb[] {
  const selectedKey = getSelectedKey(pathname);
  const section = menuItems.find((item) => item.key === selectedKey);
  if (!section || section.key === '/admin') return [{ label: 'Dashboard' }];
  const isDetail = pathname !== section.key && pathname.startsWith(`${section.key}/`);
  if (!isDetail) return [{ label: section.label }];
  return [{ label: section.label, href: section.key }, { label: 'Details' }];
}

function Breadcrumbs({ pathname }: { readonly pathname: string }) {
  const crumbs = getBreadcrumbs(pathname);
  return (
    <nav aria-label="Breadcrumb" className="min-w-0">
      <ol className="flex min-w-0 items-center gap-1.5 text-sm">
        {crumbs.map((crumb, index) => {
          const isLast = index === crumbs.length - 1;
          return (
            <li key={`${crumb.label}-${index}`} className="flex min-w-0 items-center gap-1.5">
              {index > 0 && (
                <ChevronRight className="text-foreground-muted h-3.5 w-3.5 shrink-0" aria-hidden />
              )}
              {crumb.href && !isLast ? (
                <Link
                  href={crumb.href}
                  className="text-foreground-muted hover:text-foreground truncate"
                >
                  {crumb.label}
                </Link>
              ) : (
                <span
                  className="text-foreground truncate font-semibold"
                  aria-current={isLast ? 'page' : undefined}
                >
                  {crumb.label}
                </span>
              )}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}

function Brand() {
  return (
    <Link href="/admin" className="text-foreground flex items-baseline gap-2 whitespace-nowrap">
      <span className="text-base font-bold tracking-tight">InternNexus</span>
      <span className="text-foreground-muted text-sm">Admin</span>
    </Link>
  );
}

export default function AdminLayoutClient({
  user,
  isAdmin,
  loadFailed = false,
  maintenanceEnabled = false,
  children,
}: AdminLayoutClientProps) {
  const pathname = usePathname();
  const router = useRouter();
  const selectedKey = getSelectedKey(pathname);
  const userLabel = user?.name || user?.email || 'Admin';
  const [drawerOpen, setDrawerOpen] = useState(false);
  const drawerCloseRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!drawerOpen) return;
    drawerCloseRef.current?.focus();
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setDrawerOpen(false);
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [drawerOpen]);

  const handleLogout = async () => {
    // The session is cleared locally even if backend revocation fails.
    await logoutUser();
    router.push('/');
    router.refresh();
  };

  const userMenuItems = [
    { key: 'profile', label: user?.email || 'Admin', disabled: true },
    { key: 'divider', label: '', disabled: true },
    {
      key: 'logout',
      icon: LogOut,
      label: 'Log out',
      onClick: handleLogout,
    },
  ];

  if (loadFailed) {
    return (
      <div className="bg-canvas flex min-h-screen items-center justify-center p-4">
        <AdminResult
          status="500"
          title="Unable to verify access"
          subTitle="We could not reach the server to check your admin access. Please try again."
          extra={<Button onClick={() => router.refresh()}>Retry</Button>}
        />
      </div>
    );
  }

  if (!isAdmin) {
    return (
      <div className="bg-canvas flex min-h-screen items-center justify-center p-4">
        <AdminResult
          status="403"
          title="Access Denied"
          subTitle="You do not have admin privileges to access this page."
          extra={<Button onClick={handleLogout}>Log out</Button>}
        />
      </div>
    );
  }

  return (
    <AdminToastProvider>
      <div className="bg-canvas grid min-h-screen w-full grid-cols-[220px_minmax(0,1fr)] max-[900px]:block">
        <aside className="border-border bg-surface dark:bg-nav sticky top-0 flex h-screen flex-col overflow-y-auto border-r max-[900px]:hidden">
          <div className="border-border flex h-14 shrink-0 items-center border-b px-6">
            <Brand />
          </div>
          <div className="flex-1">
            <AdminMenu sections={menuSections} selectedKey={selectedKey} />
          </div>
          <div className="border-border border-t px-3 py-3">
            <Link
              href="/"
              className="text-foreground-muted hover:bg-surface-subtle hover:text-foreground flex items-center gap-3 rounded-md px-3 py-2 text-sm"
            >
              <ExternalLink className="h-4 w-4" aria-hidden />
              View site
            </Link>
          </div>
        </aside>

        {drawerOpen && (
          <div className="fixed inset-0 z-40 min-[901px]:hidden">
            <button
              type="button"
              className="absolute inset-0 bg-black/40"
              aria-label="Close navigation"
              onClick={() => setDrawerOpen(false)}
            />
            <div
              role="dialog"
              aria-modal="true"
              aria-label="Admin navigation menu"
              className="bg-surface dark:bg-nav border-border absolute inset-y-0 left-0 flex w-72 max-w-[85vw] flex-col overflow-y-auto border-r shadow-xl"
            >
              <div className="border-border flex h-14 shrink-0 items-center justify-between border-b px-4">
                <Brand />
                <button
                  type="button"
                  onClick={() => setDrawerOpen(false)}
                  className="text-foreground-muted hover:bg-surface-subtle rounded-md p-2"
                  aria-label="Close navigation"
                  ref={drawerCloseRef}
                >
                  <X className="h-5 w-5" />
                </button>
              </div>
              <div className="flex-1">
                <AdminMenu
                  sections={menuSections}
                  selectedKey={selectedKey}
                  onNavigate={() => setDrawerOpen(false)}
                />
              </div>
              <div className="border-border border-t px-3 py-3">
                <Link
                  href="/"
                  onClick={() => setDrawerOpen(false)}
                  className="text-foreground-muted hover:bg-surface-subtle hover:text-foreground flex items-center gap-3 rounded-md px-3 py-2 text-sm"
                >
                  <ExternalLink className="h-4 w-4" aria-hidden />
                  View site
                </Link>
              </div>
            </div>
          </div>
        )}

        <div className="min-w-0">
          <header className="border-border bg-surface/95 dark:bg-nav/95 sticky top-0 z-30 flex h-14 w-full min-w-0 items-center justify-between gap-4 border-b px-6 backdrop-blur max-[900px]:px-3">
            <div className="flex min-w-0 items-center gap-2">
              <button
                type="button"
                onClick={() => setDrawerOpen(true)}
                className="text-foreground-secondary hover:bg-surface-subtle rounded-md p-2 min-[901px]:hidden"
                aria-label="Open navigation"
                aria-expanded={drawerOpen}
              >
                <Menu className="h-5 w-5" />
              </button>
              <Breadcrumbs pathname={pathname} />
            </div>
            <div className="flex shrink-0 items-center gap-3">
              <AdminDropdown
                menuLabel="User menu"
                trigger={
                  <button
                    type="button"
                    className="text-foreground inline-flex max-w-64 cursor-pointer items-center gap-2"
                    aria-label={`Open administrator menu for ${userLabel}`}
                  >
                    <AdminAvatar src={user?.image} alt={userLabel} />
                    <span className="min-w-0 truncate text-sm max-[900px]:hidden">{userLabel}</span>
                  </button>
                }
                items={userMenuItems}
              />
            </div>
          </header>

          {maintenanceEnabled && (
            <div
              role="status"
              className="border-b border-red-300 bg-red-50 px-6 py-2 text-sm text-red-800 max-[900px]:px-4 dark:border-red-900 dark:bg-red-950 dark:text-red-200"
            >
              <strong>Maintenance mode is on.</strong> The public site, API and MCP server are
              offline.{' '}
              <Link href="/admin/maintenance" className="font-medium underline">
                Manage
              </Link>
            </div>
          )}

          <main className="mx-auto w-full max-w-[1440px] min-w-0 px-6 py-6 max-[900px]:px-3 max-[900px]:py-4">
            <AdminNavigationProvider>{children}</AdminNavigationProvider>
          </main>
        </div>
      </div>
    </AdminToastProvider>
  );
}
