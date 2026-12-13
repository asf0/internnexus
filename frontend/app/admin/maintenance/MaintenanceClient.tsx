'use client';

import { useState } from 'react';
import { useRouter } from 'next/navigation';
import { Button, PageHeader, Textarea } from '@/components/ui';
import { AdminCard, AdminPopconfirm, AdminTag, useAdminMessage } from '@/components/admin/ui';
import { setMaintenanceMode, type AdminMaintenanceStatus } from '@/app/actions/admin';

const MAX_MESSAGE_LENGTH = 500;

interface MaintenanceClientProps {
  readonly initialStatus: AdminMaintenanceStatus;
}

function formatDate(value: string | null | undefined): string {
  if (!value) return '-';
  return new Date(value).toLocaleString('en-US', {
    timeZone: 'UTC',
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
    timeZoneName: 'short',
  });
}

export default function MaintenanceClient({ initialStatus }: MaintenanceClientProps) {
  const router = useRouter();
  const message = useAdminMessage();
  const [status, setStatus] = useState(initialStatus);
  const [draft, setDraft] = useState(initialStatus.message ?? '');
  const [saving, setSaving] = useState(false);

  const save = async (enabled: boolean) => {
    setSaving(true);
    try {
      const result = await setMaintenanceMode(enabled, draft.trim() || null);
      if (result.error || !result.data) {
        message.error(result.error ?? 'Failed to update maintenance mode');
        return;
      }
      setStatus(result.data);
      setDraft(result.data.message ?? '');
      message.success(enabled ? 'Maintenance mode enabled' : 'Maintenance mode disabled');
      router.refresh();
    } finally {
      setSaving(false);
    }
  };

  const tooLong = draft.length > MAX_MESSAGE_LENGTH;

  return (
    <div className="space-y-6">
      <PageHeader
        title="Maintenance mode"
        description="Take the public site, API and MCP server offline, e.g. while running a database migration. The admin panel stays available."
      />

      <AdminCard
        title="Status"
        extra={
          status.enabled ? (
            <AdminTag color="error">Site is offline</AdminTag>
          ) : (
            <AdminTag color="success">Site is live</AdminTag>
          )
        }
      >
        <div className="space-y-4">
          <div>
            <label
              htmlFor="maintenance-message"
              className="text-foreground mb-1.5 block text-sm font-medium"
            >
              Message shown to visitors (optional)
            </label>
            <Textarea
              id="maintenance-message"
              value={draft}
              onChange={(event) => setDraft(event.target.value)}
              placeholder="We are doing some scheduled maintenance and will be back shortly."
              maxLength={MAX_MESSAGE_LENGTH}
              error={tooLong ? `At most ${MAX_MESSAGE_LENGTH} characters` : undefined}
              disabled={saving}
            />
            <p className="text-foreground-muted mt-1 text-xs">
              {draft.length}/{MAX_MESSAGE_LENGTH}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            {status.enabled ? (
              <>
                <Button onClick={() => save(false)} disabled={saving}>
                  Disable maintenance mode
                </Button>
                <Button variant="secondary" onClick={() => save(true)} disabled={saving || tooLong}>
                  Update message
                </Button>
              </>
            ) : (
              <AdminPopconfirm
                title="Enable maintenance mode?"
                description="Visitors will see the maintenance page and API and MCP requests will be rejected with 503 until you turn it off."
                okText="Enable"
                okButtonProps={{ danger: true, loading: saving }}
                onConfirm={() => save(true)}
              >
                <Button disabled={saving || tooLong} className="bg-red-600 hover:bg-red-700">
                  Enable maintenance mode
                </Button>
              </AdminPopconfirm>
            )}
          </div>

          <p className="text-foreground-muted text-xs">
            Last changed: {formatDate(status.updated_at)}. Changes reach every server within about
            10 seconds. If this panel is unreachable, use{' '}
            <code className="font-mono">python -m app.maintenance on|off</code> in the backend
            container.
          </p>
        </div>
      </AdminCard>
    </div>
  );
}
