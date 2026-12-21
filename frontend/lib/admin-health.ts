import { formatRelativeTime, hoursSince } from './admin-utils';

export type HealthLevel = 'ok' | 'warn' | 'bad';

export interface HealthReading {
  readonly key: string;
  readonly title: string;
  readonly level: HealthLevel;
  readonly value: string;
  readonly detail: string;
  readonly href: string;
}

/** Pipeline runs are manual; a day and a half without a success deserves a look. */
export const PIPELINE_WARN_HOURS = 36;
export const PIPELINE_BAD_HOURS = 72;
/** Newest `last_seen` among active jobs: how stale the listings are. */
export const FRESHNESS_WARN_HOURS = 36;
export const FRESHNESS_BAD_HOURS = 96;

interface OverviewInput {
  readonly maintenance_enabled: boolean;
  readonly pipeline: {
    readonly latest_run: { readonly status: string; readonly error_step: string | null } | null;
    readonly last_success_at: string | null;
    readonly pending_commands: number;
    readonly running_commands: number;
  };
  readonly jobs: {
    readonly newest_seen_at: string | null;
    readonly newest_posted_at: string | null;
  };
  readonly boards: {
    readonly total: number;
    readonly unverified_11d: number;
    readonly unverified_14d: number;
  };
}

function byAge(hours: number | null, warn: number, bad: number): HealthLevel {
  if (hours === null || hours >= bad) return 'bad';
  if (hours >= warn) return 'warn';
  return 'ok';
}

export function pipelineReading(overview: OverviewInput, now: number): HealthReading {
  const { latest_run: latest, last_success_at: lastSuccess } = overview.pipeline;
  const since = `Last success ${formatRelativeTime(lastSuccess, now)}`;
  if (!latest) {
    return {
      key: 'pipeline',
      title: 'Pipeline',
      level: 'bad',
      value: 'Never run',
      detail: 'No pipeline runs recorded',
      href: '/admin/pipeline',
    };
  }
  if (latest.status === 'failed') {
    return {
      key: 'pipeline',
      title: 'Pipeline',
      level: 'bad',
      value: latest.error_step
        ? `Failed in ${latest.error_step.replaceAll('_', ' ')}`
        : 'Last run failed',
      detail: since,
      href: '/admin/pipeline',
    };
  }
  if (latest.status === 'running') {
    return {
      key: 'pipeline',
      title: 'Pipeline',
      level: 'ok',
      value: 'Running now',
      detail: since,
      href: '/admin/pipeline',
    };
  }
  const level = byAge(hoursSince(lastSuccess, now), PIPELINE_WARN_HOURS, PIPELINE_BAD_HOURS);
  return {
    key: 'pipeline',
    title: 'Pipeline',
    level,
    value: level === 'ok' ? 'Healthy' : 'Overdue',
    detail: since,
    href: '/admin/pipeline',
  };
}

export function freshnessReading(overview: OverviewInput, now: number): HealthReading {
  const seen = overview.jobs.newest_seen_at;
  const level = byAge(hoursSince(seen, now), FRESHNESS_WARN_HOURS, FRESHNESS_BAD_HOURS);
  return {
    key: 'freshness',
    title: 'Listings',
    level,
    value: seen ? `Seen ${formatRelativeTime(seen, now)}` : 'No active jobs',
    detail: `Newest posting ${formatRelativeTime(overview.jobs.newest_posted_at, now)}`,
    href: '/admin/jobs',
  };
}

export function boardsReading(overview: OverviewInput): HealthReading {
  const { total, unverified_11d: overdue, unverified_14d: stale14 } = overview.boards;
  let level: HealthLevel = 'ok';
  if (stale14 > 0) level = 'bad';
  else if (overdue > 0) level = 'warn';
  let value = 'All verified';
  if (stale14 > 0) value = `${stale14.toLocaleString('en-US')} unverified 14+ days`;
  else if (overdue > 0) value = `${overdue.toLocaleString('en-US')} unverified 11+ days`;
  return {
    key: 'boards',
    title: 'Boards',
    level,
    value,
    detail: `${total.toLocaleString('en-US')} boards tracked`,
    href: overdue > 0 ? '/admin/boards?min_days=11' : '/admin/boards',
  };
}

export function queueReading(overview: OverviewInput): HealthReading {
  const { pending_commands: pending, running_commands: running } = overview.pipeline;
  return {
    key: 'queue',
    title: 'Run queue',
    level: pending > 0 && running === 0 ? 'warn' : 'ok',
    value: pending > 0 ? `${pending} waiting` : 'Empty',
    detail:
      pending > 0 && running === 0 ? 'Waiting for the next pipeline process' : `${running} running`,
    href: '/admin/pipeline',
  };
}

export function maintenanceReading(overview: OverviewInput): HealthReading {
  return {
    key: 'maintenance',
    title: 'Public site',
    level: overview.maintenance_enabled ? 'bad' : 'ok',
    value: overview.maintenance_enabled ? 'In maintenance' : 'Online',
    detail: overview.maintenance_enabled
      ? 'Visitors see the maintenance page'
      : 'Maintenance mode off',
    href: '/admin/maintenance',
  };
}

export function getHealthReadings(overview: OverviewInput, now: number): HealthReading[] {
  return [
    pipelineReading(overview, now),
    freshnessReading(overview, now),
    boardsReading(overview),
    queueReading(overview),
    maintenanceReading(overview),
  ];
}
