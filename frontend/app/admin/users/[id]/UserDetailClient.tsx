'use client';

import { useState, useEffect, useCallback } from 'react';
import { useRouter } from 'next/navigation';
import { User, History, ShieldAlert } from 'lucide-react';
import { Button, Alert } from '@/components/ui';
import { AdminResult, AdminTabs, useAdminMessage } from '@/components/admin/ui';
import {
  fetchUser,
  grantAdmin,
  revokeAdmin,
  deactivateUser,
  reactivateUser,
  getUserClicks,
  updateUserNotes,
  deleteUser,
  type AdminUser,
  type UserClick,
  type PaginatedResponse,
} from '@/app/actions/admin';
import {
  UserOverviewTab,
  UserClicksTab,
  UserActionsTab,
  UserActionModals,
} from '@/components/admin/users';
import { type CurrentAdminInfo } from '@/components/admin/users/types';

interface UserDetailClientProps {
  readonly userId: string;
  /** Loaded on the server; null when the user could not be loaded. */
  readonly initialUser: AdminUser | null;
  readonly currentAdmin: CurrentAdminInfo | null;
  /** Non-404 backend/auth error message when loading the user failed. */
  readonly loadError?: string;
}

export default function UserDetailClient({
  userId,
  initialUser,
  currentAdmin,
  loadError,
}: UserDetailClientProps) {
  const router = useRouter();
  const message = useAdminMessage();

  const [user, setUser] = useState<AdminUser | null>(initialUser);
  const [activeTab, setActiveTab] = useState('overview');

  const [showGrantAdminModal, setShowGrantAdminModal] = useState(false);
  const [showRevokeAdminModal, setShowRevokeAdminModal] = useState(false);
  const [showDeactivateModal, setShowDeactivateModal] = useState(false);
  const [showReactivateModal, setShowReactivateModal] = useState(false);
  const [isActionLoading, setIsActionLoading] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const [grantRole, setGrantRole] = useState('admin');
  const [grantNotes, setGrantNotes] = useState('');

  const [notes, setNotes] = useState(initialUser?.notes || '');
  const [isNotesLoading, setIsNotesLoading] = useState(false);

  const [clicksData, setClicksData] = useState<PaginatedResponse<UserClick> | null>(null);
  const [clicksLoading, setClicksLoading] = useState(false);
  const [clicksPage, setClicksPage] = useState(1);
  const clicksPageSize = 10;

  const fetchClicks = useCallback(
    async (page: number) => {
      setClicksLoading(true);
      try {
        const result = await getUserClicks(userId, page, clicksPageSize);
        if (result.data) {
          setClicksData(result.data);
          setClicksPage(page);
        } else {
          message.error(result.error || 'Failed to load the click history. Please try again.');
        }
      } catch {
        message.error('Failed to load the click history. Please try again.');
      } finally {
        setClicksLoading(false);
      }
    },
    [userId, message]
  );

  useEffect(() => {
    if (activeTab === 'clicks' && !clicksData) {
      fetchClicks(1);
    }
  }, [activeTab, clicksData, fetchClicks]);

  // After a change: reload this user, and refresh the route so the router
  // cache (which Back/Forward restores) holds the new data, not the old.
  const refreshUser = async () => {
    router.refresh();
    try {
      const userResult = await fetchUser(userId);
      if (userResult.data) {
        setUser(userResult.data);
        setNotes(userResult.data.notes || '');
      }
    } catch {
      // The change itself worked; only this page's copy of the user is stale.
    }
  };

  const openModal = (setter: (value: boolean) => void) => {
    setActionError(null);
    setter(true);
  };

  const closeModal = (setter: (value: boolean) => void) => {
    setActionError(null);
    setter(false);
  };

  const handleGrantAdmin = async () => {
    setIsActionLoading(true);
    setActionError(null);

    try {
      const result = await grantAdmin(
        userId,
        grantRole as 'admin' | 'super_admin',
        grantNotes || undefined
      );

      if (result.data || ('success' in result && result.success)) {
        setShowGrantAdminModal(false);
        setGrantRole('admin');
        setGrantNotes('');
        message.success('Admin access granted successfully');
        await refreshUser();
      } else {
        setActionError(result.error || 'An error occurred');
      }
    } catch {
      setActionError('An error occurred. Please try again.');
    } finally {
      setIsActionLoading(false);
    }
  };

  const handleRevokeAdmin = async () => {
    setIsActionLoading(true);
    setActionError(null);

    try {
      const result = await revokeAdmin(userId);

      if ('success' in result && result.success) {
        setShowRevokeAdminModal(false);
        message.success('Admin access revoked successfully');
        await refreshUser();
      } else {
        setActionError(result.error || 'An error occurred');
      }
    } catch {
      setActionError('An error occurred. Please try again.');
    } finally {
      setIsActionLoading(false);
    }
  };

  const handleDeactivate = async () => {
    setIsActionLoading(true);
    setActionError(null);

    try {
      const result = await deactivateUser(userId);

      if ('success' in result && result.success) {
        setShowDeactivateModal(false);
        message.success('User deactivated successfully');
        await refreshUser();
      } else {
        setActionError(result.error || 'An error occurred');
      }
    } catch {
      setActionError('An error occurred. Please try again.');
    } finally {
      setIsActionLoading(false);
    }
  };

  const handleReactivate = async () => {
    setIsActionLoading(true);
    setActionError(null);

    try {
      const result = await reactivateUser(userId);

      if ('success' in result && result.success) {
        setShowReactivateModal(false);
        message.success('User reactivated successfully');
        await refreshUser();
      } else {
        setActionError(result.error || 'An error occurred');
      }
    } catch {
      setActionError('An error occurred. Please try again.');
    } finally {
      setIsActionLoading(false);
    }
  };

  const handleSaveNotes = async () => {
    setIsNotesLoading(true);
    try {
      const result = await updateUserNotes(userId, notes || null);
      if (result.success) {
        message.success('Notes saved successfully');
        await refreshUser();
      } else {
        message.error(result.error || 'Failed to save notes');
      }
    } catch {
      message.error('Failed to save notes. Please try again.');
    } finally {
      setIsNotesLoading(false);
    }
  };

  const handleDeleteUser = async () => {
    setIsActionLoading(true);
    try {
      const result = await deleteUser(userId);
      if (result.success) {
        message.success('User deleted successfully');
        // Replace, so Back can't return to the deleted user.
        router.replace('/admin/users');
      } else {
        message.error(result.error || 'Failed to delete user');
      }
    } catch {
      message.error('Failed to delete user. Please try again.');
    } finally {
      setIsActionLoading(false);
    }
  };

  const handleClicksPageChange = (page: number) => {
    void fetchClicks(page);
  };

  if (!user) {
    if (loadError) {
      return (
        <AdminResult
          status="500"
          title="Unable to load user"
          subTitle={loadError}
          extra={
            <div className="flex items-center justify-center gap-2">
              <Button variant="primary" onClick={() => router.refresh()}>
                Retry
              </Button>
              <Button variant="secondary" onClick={() => router.push('/admin/users')}>
                Back to Users
              </Button>
            </div>
          }
        />
      );
    }

    return (
      <AdminResult
        status="404"
        title="User Not Found"
        subTitle="The requested user could not be found."
        extra={
          <Button variant="primary" onClick={() => router.push('/admin/users')}>
            Back to Users
          </Button>
        }
      />
    );
  }

  const tabItems = [
    {
      key: 'overview',
      label: (
        <span className="flex items-center gap-2">
          <User className="h-4 w-4" />
          Overview
        </span>
      ),
      children: <UserOverviewTab user={user} />,
    },
    {
      key: 'clicks',
      label: (
        <span className="flex items-center gap-2">
          <History className="h-4 w-4" />
          Click History
        </span>
      ),
      children: (
        <UserClicksTab
          clicksData={clicksData}
          clicksLoading={clicksLoading}
          clicksPage={clicksPage}
          pageSize={clicksPageSize}
          onPageChange={handleClicksPageChange}
        />
      ),
    },
    {
      key: 'actions',
      label: (
        <span className="flex items-center gap-2">
          <ShieldAlert className="h-4 w-4" />
          Admin Actions
        </span>
      ),
      children: (
        <UserActionsTab
          user={user}
          currentAdmin={currentAdmin}
          notes={notes}
          isNotesLoading={isNotesLoading}
          isActionLoading={isActionLoading}
          onNotesChange={setNotes}
          onSaveNotes={handleSaveNotes}
          onGrantAdminClick={() => openModal(setShowGrantAdminModal)}
          onRevokeAdminClick={() => openModal(setShowRevokeAdminModal)}
          onDeactivateClick={() => openModal(setShowDeactivateModal)}
          onReactivateClick={() => openModal(setShowReactivateModal)}
          onDeleteUser={handleDeleteUser}
        />
      ),
    },
  ];

  return (
    <>
      <div className="space-y-6">
        <div className="flex items-center justify-between">
          <div>
            <h1 className="text-foreground text-2xl font-bold">User: {user.name || user.email}</h1>
          </div>
          <Button variant="secondary" onClick={() => router.push('/admin/users')}>
            Back to Users
          </Button>
        </div>

        {actionError && (
          <Alert type="error" className="mb-4">
            {actionError}
          </Alert>
        )}

        <AdminTabs activeKey={activeTab} onChange={setActiveTab} items={tabItems} />
      </div>

      <UserActionModals
        user={user}
        showGrantAdminModal={showGrantAdminModal}
        showRevokeAdminModal={showRevokeAdminModal}
        showDeactivateModal={showDeactivateModal}
        showReactivateModal={showReactivateModal}
        grantRole={grantRole}
        grantNotes={grantNotes}
        isActionLoading={isActionLoading}
        actionError={actionError}
        onCloseGrantModal={() => closeModal(setShowGrantAdminModal)}
        onCloseRevokeModal={() => closeModal(setShowRevokeAdminModal)}
        onCloseDeactivateModal={() => closeModal(setShowDeactivateModal)}
        onCloseReactivateModal={() => closeModal(setShowReactivateModal)}
        onGrantRoleChange={setGrantRole}
        onGrantNotesChange={setGrantNotes}
        onGrantAdmin={handleGrantAdmin}
        onRevokeAdmin={handleRevokeAdmin}
        onDeactivate={handleDeactivate}
        onReactivate={handleReactivate}
      />
    </>
  );
}
