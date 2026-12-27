import type { ReactNode } from 'react';
import { Loader2, UserCog, ShieldAlert, Ban, RotateCcw, type LucideIcon } from 'lucide-react';
import { Button, Alert, IconContainer, Input } from '@/components/ui';
import { SingleSelect } from '@/components/ui/SingleSelect';
import { Modal } from '@/components/modals';
import { type AdminUser } from '@/app/actions/admin';

interface ConfirmUserActionModalProps {
  readonly isOpen: boolean;
  readonly onClose: () => void;
  readonly onConfirm: () => void;
  readonly icon: LucideIcon;
  readonly iconColor: 'red' | 'green';
  readonly title: string;
  readonly prompt: ReactNode;
  readonly noticeType: 'warning' | 'info';
  readonly notice: string;
  readonly confirmLabel: string;
  readonly danger?: boolean;
  readonly isActionLoading: boolean;
  readonly actionError: string | null;
}

function ConfirmUserActionModal({
  isOpen,
  onClose,
  onConfirm,
  icon,
  iconColor,
  title,
  prompt,
  noticeType,
  notice,
  confirmLabel,
  danger,
  isActionLoading,
  actionError,
}: ConfirmUserActionModalProps) {
  return (
    <Modal
      isOpen={isOpen}
      onClose={onClose}
      title={
        <div className="flex items-center gap-3">
          <IconContainer icon={icon} color={iconColor} />
          <span>{title}</span>
        </div>
      }
      size="md"
    >
      <div className="space-y-4">
        <p className="text-foreground-muted">{prompt}</p>

        <Alert type={noticeType}>{notice}</Alert>

        {actionError && <Alert type="error">{actionError}</Alert>}

        <div className="flex gap-3 pt-4">
          <Button variant="secondary" onClick={onClose} className="flex-1">
            Cancel
          </Button>
          <Button
            variant="primary"
            onClick={onConfirm}
            disabled={isActionLoading}
            className={`flex-1${danger ? 'bg-red-600 hover:bg-red-700' : ''}`}
          >
            {isActionLoading ? <Loader2 className="h-4 w-4 animate-spin" /> : confirmLabel}
          </Button>
        </div>
      </div>
    </Modal>
  );
}

interface UserActionModalsProps {
  readonly user: AdminUser;
  readonly showGrantAdminModal: boolean;
  readonly showRevokeAdminModal: boolean;
  readonly showDeactivateModal: boolean;
  readonly showReactivateModal: boolean;
  readonly grantRole: string;
  readonly grantNotes: string;
  readonly isActionLoading: boolean;
  readonly actionError: string | null;
  readonly onCloseGrantModal: () => void;
  readonly onCloseRevokeModal: () => void;
  readonly onCloseDeactivateModal: () => void;
  readonly onCloseReactivateModal: () => void;
  readonly onGrantRoleChange: (role: string) => void;
  readonly onGrantNotesChange: (notes: string) => void;
  readonly onGrantAdmin: () => void;
  readonly onRevokeAdmin: () => void;
  readonly onDeactivate: () => void;
  readonly onReactivate: () => void;
}

export function UserActionModals({
  user,
  showGrantAdminModal,
  showRevokeAdminModal,
  showDeactivateModal,
  showReactivateModal,
  grantRole,
  grantNotes,
  isActionLoading,
  actionError,
  onCloseGrantModal,
  onCloseRevokeModal,
  onCloseDeactivateModal,
  onCloseReactivateModal,
  onGrantRoleChange,
  onGrantNotesChange,
  onGrantAdmin,
  onRevokeAdmin,
  onDeactivate,
  onReactivate,
}: UserActionModalsProps) {
  return (
    <>
      <Modal
        isOpen={showGrantAdminModal}
        onClose={onCloseGrantModal}
        title={
          <div className="flex items-center gap-3">
            <IconContainer icon={UserCog} color="purple" />
            <span>Grant Admin Access</span>
          </div>
        }
        size="md"
      >
        <div className="space-y-4">
          <p className="text-foreground-muted">
            Grant admin privileges to <strong>{user.email}</strong>
          </p>

          <div>
            <p className="text-foreground-secondary mb-2 block text-sm font-medium">Admin Role</p>
            <SingleSelect
              ariaLabel="Admin role"
              options={[
                { value: 'admin', label: 'Admin' },
                { value: 'super_admin', label: 'Super Admin' },
              ]}
              value={grantRole}
              onChange={onGrantRoleChange}
              placeholder="Select role"
            />
          </div>

          <div>
            <label
              htmlFor="grant-admin-notes"
              className="text-foreground-secondary mb-2 block text-sm font-medium"
            >
              Notes (optional)
            </label>
            <Input
              id="grant-admin-notes"
              type="text"
              value={grantNotes}
              onChange={(e) => onGrantNotesChange(e.target.value)}
              placeholder="Reason for granting admin access..."
            />
          </div>

          {actionError && <Alert type="error">{actionError}</Alert>}

          <div className="flex gap-3 pt-4">
            <Button variant="secondary" onClick={onCloseGrantModal} className="flex-1">
              Cancel
            </Button>
            <Button
              variant="primary"
              onClick={onGrantAdmin}
              disabled={isActionLoading}
              className="flex-1"
            >
              {isActionLoading ? <Loader2 className="h-4 w-4 animate-spin" /> : 'Grant Access'}
            </Button>
          </div>
        </div>
      </Modal>

      <ConfirmUserActionModal
        isOpen={showRevokeAdminModal}
        onClose={onCloseRevokeModal}
        onConfirm={onRevokeAdmin}
        icon={ShieldAlert}
        iconColor="red"
        title="Revoke Admin Access"
        prompt={
          <>
            Are you sure you want to revoke admin access from <strong>{user.email}</strong>?
          </>
        }
        noticeType="warning"
        notice="This action will remove all admin privileges from this user. They will no longer be able to access the admin panel."
        confirmLabel="Revoke Access"
        danger
        isActionLoading={isActionLoading}
        actionError={actionError}
      />

      <ConfirmUserActionModal
        isOpen={showDeactivateModal}
        onClose={onCloseDeactivateModal}
        onConfirm={onDeactivate}
        icon={Ban}
        iconColor="red"
        title="Deactivate User"
        prompt={
          <>
            Are you sure you want to deactivate <strong>{user.email}</strong>?
          </>
        }
        noticeType="warning"
        notice="This will prevent the user from logging in and accessing their account. The user can be reactivated later."
        confirmLabel="Deactivate"
        danger
        isActionLoading={isActionLoading}
        actionError={actionError}
      />

      <ConfirmUserActionModal
        isOpen={showReactivateModal}
        onClose={onCloseReactivateModal}
        onConfirm={onReactivate}
        icon={RotateCcw}
        iconColor="green"
        title="Reactivate User"
        prompt={
          <>
            Are you sure you want to reactivate <strong>{user.email}</strong>?
          </>
        }
        noticeType="info"
        notice="This will restore the user's access to their account. They will be able to log in again."
        confirmLabel="Reactivate"
        isActionLoading={isActionLoading}
        actionError={actionError}
      />
    </>
  );
}
