'use client';

import { formatDisplayDate, formatRelativeDate } from '@/lib/format-date';
import Link from 'next/link';
import { Bookmark, BookmarkCheck, CircleCheck, CheckCircle2 } from 'lucide-react';
import { Badge, IconButton } from '@/components/ui';
import { JOB_TYPE_LABEL_MAP, WORK_MODE_LABEL_MAP } from '@/lib/constants';
import { getMatchColor, isJobNew } from '@/lib/utils';
import { CompanyAvatar } from './CompanyAvatar';
import type { JobSummary } from '@/lib/types/job';

interface JobCardProps {
  readonly job: JobSummary;
  readonly isSelected: boolean;
  readonly matchPercentage?: number;
  readonly onClick: () => void;
  readonly isSaved?: boolean;
  readonly onToggleSave?: (shouldSave: boolean) => void;
  readonly isSavePending?: boolean;
  readonly isApplied?: boolean;
  readonly onToggleApplied?: (shouldApply: boolean) => void;
  readonly isAppliedPending?: boolean;
}

export function JobCard({
  job,
  isSelected,
  matchPercentage,
  onClick,
  isSaved = false,
  onToggleSave,
  isSavePending = false,
  isApplied = false,
  onToggleApplied,
  isAppliedPending = false,
}: JobCardProps) {
  const actions = (
    <>
      {onToggleApplied && (
        <IconButton
          type="button"
          variant="ghost"
          onClick={(event) => {
            event.stopPropagation();
            onToggleApplied(!isApplied);
          }}
          disabled={isAppliedPending}
          label={isApplied ? 'Mark as not applied' : 'Mark as applied'}
          aria-busy={isAppliedPending}
        >
          {isApplied ? (
            <CheckCircle2 className="text-success h-4 w-4" />
          ) : (
            <CircleCheck className="h-4 w-4" />
          )}
        </IconButton>
      )}
      {onToggleSave && (
        <IconButton
          type="button"
          variant="ghost"
          onClick={(event) => {
            event.stopPropagation();
            onToggleSave(!isSaved);
          }}
          disabled={isSavePending}
          label={isSaved ? 'Unsave job' : 'Save job'}
          aria-busy={isSavePending}
        >
          {isSaved ? (
            <BookmarkCheck className="text-accent h-4 w-4" />
          ) : (
            <Bookmark className="h-4 w-4" />
          )}
        </IconButton>
      )}
    </>
  );

  return (
    <article
      aria-label={`${job.title} at ${job.company}`}
      className={`relative mb-3 rounded-xl border p-4 transition-colors sm:p-5 ${
        isSelected
          ? 'border-accent bg-surface-raised ring-accent ring-1'
          : 'border-border bg-surface hover:border-accent/60'
      }`}
    >
      {/* Grid: the action buttons sit top right from sm up, and join the chip
          row on phones so the title keeps the full width. */}
      <div className="grid grid-cols-[auto_minmax(0,1fr)_auto] gap-x-3 sm:gap-x-4">
        <CompanyAvatar company={job.company} className="row-span-2" />
        <div className="col-span-2 min-w-0 sm:col-span-1">
          <h3 className="text-base leading-snug font-semibold break-words sm:text-lg">
            <Link
              href={`/jobs/${job.id}`}
              prefetch={false}
              aria-expanded={isSelected}
              onClick={(event) => {
                if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) {
                  event.stopPropagation();
                  return;
                }
                event.preventDefault();
                event.stopPropagation();
                onClick();
              }}
              className="text-foreground focus-visible:ring-focus-ring underline-offset-4 after:absolute after:inset-0 after:content-[''] hover:underline focus-visible:rounded-sm focus-visible:ring-2 focus-visible:outline-none"
            >
              {job.title}
            </Link>
          </h3>
          <p className="text-foreground-secondary mt-0.5 text-sm">
            <span className="text-foreground font-medium">{job.company}</span>
            <span aria-hidden="true"> · </span>
            <span>{job.location}</span>
          </p>
        </div>
        <div className="col-start-2 row-start-2 mt-3 flex flex-wrap items-center gap-2">
          {matchPercentage !== undefined && (
            <span
              className={`rounded-full px-2.5 py-0.5 text-xs font-medium ${getMatchColor(matchPercentage)}`}
            >
              {matchPercentage.toFixed(0)}% match
            </span>
          )}
          {job.posted_at && isJobNew(job.posted_at) && <Badge variant="success">New</Badge>}
          {job.job_type && (
            <Badge variant="outline">{JOB_TYPE_LABEL_MAP[job.job_type] || job.job_type}</Badge>
          )}
          {job.work_mode && (
            <Badge variant="outline">{WORK_MODE_LABEL_MAP[job.work_mode] || job.work_mode}</Badge>
          )}
          {job.posted_at && (
            <time
              dateTime={job.posted_at}
              title={`Posted ${formatDisplayDate(job.posted_at)}`}
              className="text-foreground-muted relative z-10 text-xs"
              suppressHydrationWarning
            >
              <span className="sr-only">Posted </span>
              {formatRelativeDate(job.posted_at)}
            </time>
          )}
        </div>
        {(onToggleApplied || onToggleSave) && (
          <div className="relative z-10 col-start-3 row-start-2 flex items-center gap-1 self-end sm:row-start-1 sm:self-start">
            {actions}
          </div>
        )}
      </div>
    </article>
  );
}
