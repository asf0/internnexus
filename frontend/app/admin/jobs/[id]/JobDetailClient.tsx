'use client';

import { useState } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { Ban, CheckCircle, ExternalLink, Loader2, Save, ScrollText, Trash2 } from 'lucide-react';
import { Button, Input, PageHeader } from '@/components/ui';
import { SingleSelect } from '@/components/ui/SingleSelect';
import {
  AdminCard,
  AdminPopconfirm,
  AdminResult,
  AdminTag,
  AdminTime,
  useAdminMessage,
} from '@/components/admin/ui';
import { toSafeHttpUrl } from '@/lib/utils';
import {
  JOB_TYPE_OPTIONS,
  WORK_MODE_OPTIONS,
  jobTypeColor,
  jobTypeLabel,
  workModeColor,
  workModeLabel,
} from '@/lib/admin-utils';
import { updateJob, deactivateJob, hardDeleteJob, type AdminJob } from '@/app/actions/admin';

/** Only the fields this form edits go to PATCH /admin/jobs/{id}. */
interface EditableJob {
  title: string;
  company: string;
  location: string;
  job_category: string;
  job_type: string;
  work_mode: string;
}

function toEditable(job: AdminJob): EditableJob {
  return {
    title: job.title ?? '',
    company: job.company ?? '',
    location: job.location ?? '',
    job_category: job.job_category ?? '',
    job_type: job.job_type ?? '',
    work_mode: job.work_mode ?? '',
  };
}

function Field({
  id,
  label,
  required,
  children,
}: {
  readonly id?: string;
  readonly label: string;
  readonly required?: boolean;
  readonly children: React.ReactNode;
}) {
  const labelClass = 'text-foreground-secondary mb-1 block text-sm font-medium';
  return (
    <div className="min-w-0">
      {id ? (
        <label htmlFor={id} className={labelClass}>
          {label}
          {required && <span className="text-danger-text"> (required)</span>}
        </label>
      ) : (
        <p className={labelClass}>{label}</p>
      )}
      {children}
    </div>
  );
}

function Stat({ label, children }: { readonly label: string; readonly children: React.ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-foreground-muted text-xs">{label}</dt>
      <dd className="text-foreground mt-0.5 truncate text-sm">{children}</dd>
    </div>
  );
}

interface JobDetailClientProps {
  readonly jobId: string;
  /** Loaded on the server; null when the job could not be loaded. */
  readonly initialJob: AdminJob | null;
  /** Non-404 backend/auth error message when loading the job failed. */
  readonly loadError?: string;
}

export default function JobDetailClient({ jobId, initialJob, loadError }: JobDetailClientProps) {
  const router = useRouter();
  const message = useAdminMessage();

  const [job, setJob] = useState<AdminJob | null>(initialJob);
  const [form, setForm] = useState<EditableJob | null>(() =>
    initialJob ? toEditable(initialJob) : null
  );
  const [isSaving, setIsSaving] = useState(false);
  const [isTogglingStatus, setIsTogglingStatus] = useState(false);
  const [isHardDeleting, setIsHardDeleting] = useState(false);

  const handleChange = (field: keyof EditableJob, value: string) => {
    setForm((prev) => (prev ? { ...prev, [field]: value } : prev));
  };

  const isDirty =
    job !== null &&
    form !== null &&
    (Object.keys(form) as (keyof EditableJob)[]).some((key) => form[key] !== toEditable(job)[key]);

  const handleSave = async (e: React.SyntheticEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!form || !job) return;
    if (!form.title.trim() || !form.company.trim()) {
      message.error('Title and company are required');
      return;
    }
    setIsSaving(true);
    try {
      const result = await updateJob(jobId, {
        title: form.title.trim(),
        company: form.company.trim(),
        location: form.location,
        job_category: form.job_category.trim() || null,
        job_type: form.job_type || null,
        work_mode: form.work_mode || null,
      });
      if (result.data) {
        setJob(result.data);
        setForm(toEditable(result.data));
        // So the router cache (restored on Back/Forward) holds the saved job.
        router.refresh();
        message.success('Changes saved');
      } else {
        message.error(result.error || 'Failed to save changes');
      }
    } catch {
      message.error('Failed to save changes. Please try again.');
    } finally {
      setIsSaving(false);
    }
  };

  const handleDeactivate = async () => {
    setIsTogglingStatus(true);
    try {
      const result = await deactivateJob(jobId);
      if (result.success) {
        setJob((prev) => (prev ? { ...prev, is_active: false } : prev));
        router.refresh();
        message.success('Job deactivated. It is hidden from the site.');
      } else {
        message.error(result.error || 'Failed to deactivate job');
      }
    } catch {
      message.error('Failed to deactivate job. Please try again.');
    } finally {
      setIsTogglingStatus(false);
    }
  };

  const handleReactivate = async () => {
    setIsTogglingStatus(true);
    try {
      const result = await updateJob(jobId, { is_active: true });
      if (result.data) {
        setJob(result.data);
        router.refresh();
        message.success('Job reactivated. It is visible on the site again.');
      } else {
        message.error(result.error || 'Failed to reactivate job');
      }
    } catch {
      message.error('Failed to reactivate job. Please try again.');
    } finally {
      setIsTogglingStatus(false);
    }
  };

  const handleHardDelete = async () => {
    setIsHardDeleting(true);
    try {
      const result = await hardDeleteJob(jobId);
      if (result.success) {
        message.success('Job deleted permanently');
        // Replace, so Back can't return to the deleted job.
        router.replace('/admin/jobs');
      } else {
        message.error(result.error || 'Failed to delete job');
        setIsHardDeleting(false);
      }
    } catch {
      message.error('Failed to delete job. Please try again.');
      setIsHardDeleting(false);
    }
  };

  if (!job || !form) {
    if (loadError) {
      return (
        <AdminResult
          status="500"
          title="Unable to load job"
          subTitle={loadError}
          extra={
            <div className="flex items-center justify-center gap-2">
              <Button variant="primary" onClick={() => router.refresh()}>
                Retry
              </Button>
              <Button variant="secondary" onClick={() => router.push('/admin/jobs')}>
                Back to jobs
              </Button>
            </div>
          }
        />
      );
    }

    return (
      <AdminResult
        status="404"
        title="Job not found"
        subTitle="It may have been deleted permanently."
        extra={
          <Button variant="primary" onClick={() => router.push('/admin/jobs')}>
            Back to jobs
          </Button>
        }
      />
    );
  }

  const safeApplyUrl = toSafeHttpUrl(job.apply_url);

  return (
    <div className="space-y-6">
      <PageHeader
        title={job.title || 'Untitled job'}
        description={[job.company, job.location].filter(Boolean).join(', ')}
        actions={
          <>
            {job.is_active && (
              <Button variant="outline" size="sm" asChild>
                <Link href={`/jobs/${job.id}`} target="_blank" rel="noopener noreferrer">
                  <ExternalLink className="h-4 w-4" />
                  View on site
                </Link>
              </Button>
            )}
            {safeApplyUrl && (
              <Button variant="outline" size="sm" asChild>
                <a href={safeApplyUrl} target="_blank" rel="noopener noreferrer">
                  <ExternalLink className="h-4 w-4" />
                  Apply page
                </a>
              </Button>
            )}
            <Button variant="ghost" size="sm" asChild>
              <Link href={`/admin/audit-log?target_id=${job.id}`}>
                <ScrollText className="h-4 w-4" />
                History
              </Link>
            </Button>
          </>
        }
      />

      <div className="flex flex-wrap items-center gap-2">
        <AdminTag color={job.is_active ? 'success' : 'default'}>
          {job.is_active ? 'Active' : 'Inactive, hidden from the site'}
        </AdminTag>
        <AdminTag>{job.source}</AdminTag>
        {job.job_category && <AdminTag color="blue">{job.job_category}</AdminTag>}
        {job.job_type && (
          <AdminTag color={jobTypeColor(job.job_type)}>{jobTypeLabel(job.job_type)}</AdminTag>
        )}
        {job.work_mode && (
          <AdminTag color={workModeColor(job.work_mode)}>{workModeLabel(job.work_mode)}</AdminTag>
        )}
      </div>

      <dl className="border-border bg-surface grid grid-cols-2 gap-4 rounded-lg border px-5 py-4 sm:grid-cols-4">
        <Stat label="Apply clicks">
          <span className="tabular-nums">{(job.click_count ?? 0).toLocaleString('en-US')}</span>
        </Stat>
        <Stat label="Posted">
          <AdminTime value={job.posted_at} fallback="Unknown" />
        </Stat>
        <Stat label="Last seen">
          <AdminTime value={job.created_at} fallback="Unknown" />
        </Stat>
        <Stat label="Location detail">
          {[job.city, job.state, job.country].filter(Boolean).join(', ') || '—'}
        </Stat>
      </dl>

      <div className="grid grid-cols-1 gap-6 xl:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <AdminCard title="Edit details">
          <form onSubmit={handleSave} className="space-y-4">
            <Field id="edit-job-title" label="Title" required>
              <Input
                id="edit-job-title"
                value={form.title}
                onChange={(e) => handleChange('title', e.target.value)}
              />
            </Field>
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
              <Field id="edit-job-company" label="Company" required>
                <Input
                  id="edit-job-company"
                  value={form.company}
                  onChange={(e) => handleChange('company', e.target.value)}
                />
              </Field>
              <Field id="edit-job-location" label="Location">
                <Input
                  id="edit-job-location"
                  value={form.location}
                  onChange={(e) => handleChange('location', e.target.value)}
                />
              </Field>
              <Field id="edit-job-category" label="Category">
                <Input
                  id="edit-job-category"
                  value={form.job_category}
                  onChange={(e) => handleChange('job_category', e.target.value)}
                />
              </Field>
              <Field label="Job type">
                <SingleSelect
                  ariaLabel="Job type"
                  options={[{ value: '', label: 'Not set' }, ...JOB_TYPE_OPTIONS]}
                  value={form.job_type}
                  onChange={(value) => handleChange('job_type', value)}
                  placeholder="Not set"
                />
              </Field>
              <Field label="Work mode">
                <SingleSelect
                  ariaLabel="Work mode"
                  options={[{ value: '', label: 'Not set' }, ...WORK_MODE_OPTIONS]}
                  value={form.work_mode}
                  onChange={(value) => handleChange('work_mode', value)}
                  placeholder="Not set"
                />
              </Field>
            </div>
            <div className="border-border flex items-center justify-end gap-3 border-t pt-4">
              {isDirty && <span className="text-foreground-muted text-sm">Unsaved changes</span>}
              <Button
                type="button"
                variant="ghost"
                disabled={!isDirty || isSaving}
                onClick={() => setForm(toEditable(job))}
              >
                Discard
              </Button>
              <Button type="submit" variant="primary" disabled={!isDirty || isSaving}>
                {isSaving ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <Save className="h-4 w-4" />
                )}
                Save changes
              </Button>
            </div>
          </form>
        </AdminCard>

        <AdminCard
          title="Description"
          description={
            job.description_truncated ? 'Shortened; the full text is on the apply page' : undefined
          }
        >
          {job.description_html ? (
            <div
              className="prose prose-sm text-foreground-secondary dark:prose-invert max-h-[32rem] max-w-none overflow-auto"
              // Sanitized by the backend (app/schemas/mappers.py sanitize_description).
              dangerouslySetInnerHTML={{ __html: job.description_html }}
            />
          ) : (
            <p className="text-foreground-muted text-sm">No description available.</p>
          )}
        </AdminCard>
      </div>

      <AdminCard title="Visibility">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <p className="text-foreground-secondary text-sm">
            {job.is_active
              ? 'This job is listed on the site. Deactivating hides it but keeps its data and clicks.'
              : 'This job is hidden from the site and search.'}
          </p>
          {job.is_active ? (
            <AdminPopconfirm
              title="Deactivate this job?"
              description="It disappears from the site and search. The pipeline will not reactivate it until an admin reactivates it."
              onConfirm={handleDeactivate}
              okText="Deactivate"
              cancelText="Cancel"
              okButtonProps={{ danger: true, loading: isTogglingStatus }}
            >
              <Button variant="outline" disabled={isTogglingStatus}>
                {isTogglingStatus ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <Ban className="h-4 w-4" />
                )}
                Deactivate
              </Button>
            </AdminPopconfirm>
          ) : (
            <Button variant="primary" onClick={handleReactivate} disabled={isTogglingStatus}>
              {isTogglingStatus ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <CheckCircle className="h-4 w-4" />
              )}
              Reactivate
            </Button>
          )}
        </div>
      </AdminCard>

      <section
        aria-labelledby="danger-heading"
        className="border-danger/40 rounded-lg border px-5 py-4"
      >
        <h2 id="danger-heading" className="text-danger-text text-base font-semibold">
          Delete permanently
        </h2>
        <div className="mt-2 flex flex-wrap items-center justify-between gap-4">
          <p className="text-foreground-secondary text-sm">
            {job.is_active
              ? 'Deactivate the job first. Deleting removes it, its click history and every user’s saved and applied records of it.'
              : 'Removes the job, its click history and every user’s saved and applied records of it. This cannot be undone.'}
          </p>
          <AdminPopconfirm
            title="Delete this job permanently?"
            description="The job, its clicks and users’ saved and applied records of it are removed and cannot be restored."
            onConfirm={handleHardDelete}
            okText="Delete permanently"
            cancelText="Cancel"
            okButtonProps={{ danger: true, loading: isHardDeleting }}
          >
            <Button
              variant="outline"
              disabled={job.is_active || isHardDeleting}
              className="border-danger/50 text-danger-text hover:bg-danger/10"
            >
              {isHardDeleting ? (
                <Loader2 className="h-4 w-4 animate-spin" />
              ) : (
                <Trash2 className="h-4 w-4" />
              )}
              Delete permanently
            </Button>
          </AdminPopconfirm>
        </div>
      </section>
    </div>
  );
}
