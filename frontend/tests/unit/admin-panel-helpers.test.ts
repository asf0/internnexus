import { describe, expect, it } from 'vitest';
import {
  formatAdminDateTime,
  formatDuration,
  formatRelativeTime,
  humanize,
  jobTypeColor,
  jobTypeLabel,
  percentChange,
  workModeColor,
  workModeLabel,
} from '@/lib/admin-utils';
import {
  boardsReading,
  freshnessReading,
  getHealthReadings,
  maintenanceReading,
  pipelineReading,
  queueReading,
} from '@/lib/admin-health';
import { getStepStates, parseRunResults, RUNNABLE_STEPS, stepLabel } from '@/lib/pipeline-results';

const NOW = Date.parse('2026-12-14T12:00:00Z');
const hoursAgo = (hours: number) => new Date(NOW - hours * 3_600_000).toISOString();

describe('job enum labels', () => {
  it('maps the stored enum values, not display strings', () => {
    // Regression: the list page used to key colours on "Full-time"/"On-site",
    // which the API never returns, so every tag was grey snake_case.
    expect(jobTypeLabel('full_time')).toBe('Full-time');
    expect(jobTypeLabel('internship')).toBe('Internship');
    expect(workModeLabel('on_site')).toBe('On-site');
    expect(jobTypeColor('internship')).toBe('purple');
    expect(workModeColor('remote')).toBe('green');
  });

  it('falls back gracefully for unknown or empty values', () => {
    expect(jobTypeLabel(null)).toBeNull();
    expect(jobTypeLabel('apprenticeship')).toBe('Apprenticeship');
    expect(jobTypeColor('apprenticeship')).toBe('default');
    expect(humanize('pipeline_command')).toBe('Pipeline command');
  });
});

describe('time formatting', () => {
  it('formats relative times in both directions', () => {
    expect(formatRelativeTime(hoursAgo(0.001), NOW)).toBe('just now');
    expect(formatRelativeTime(hoursAgo(0.5), NOW)).toBe('30 min ago');
    expect(formatRelativeTime(hoursAgo(3), NOW)).toBe('3 h ago');
    expect(formatRelativeTime(hoursAgo(24), NOW)).toBe('1 day ago');
    expect(formatRelativeTime(hoursAgo(-72), NOW)).toBe('in 3 days');
    expect(formatRelativeTime(null, NOW)).toBe('never');
    expect(formatRelativeTime('not a date', NOW)).toBe('never');
  });

  it('formats a fixed zone deterministically for server rendering', () => {
    expect(formatAdminDateTime('2026-12-14T12:05:00Z', '—', 'UTC')).toContain('UTC');
    expect(formatAdminDateTime(null)).toBe('—');
  });

  it('formats durations', () => {
    expect(formatDuration('2026-12-14T12:00:00Z', '2026-12-14T12:00:42Z')).toBe('42s');
    expect(formatDuration('2026-12-14T12:00:00Z', '2026-12-14T12:03:05Z')).toBe('3m 5s');
    expect(formatDuration('2026-12-14T12:00:00Z', '2026-12-14T14:10:00Z')).toBe('2h 10m');
    expect(formatDuration('2026-12-14T12:00:00Z', '2026-12-14T11:00:00Z')).toBe('—');
  });

  it('has no percentage change without a baseline', () => {
    expect(percentChange(10, 0)).toBeNull();
    expect(percentChange(15, 10)).toBe(50);
    expect(percentChange(5, 10)).toBe(-50);
  });
});

const healthyOverview = {
  maintenance_enabled: false,
  pipeline: {
    latest_run: { status: 'completed', error_step: null },
    last_success_at: hoursAgo(2),
    pending_commands: 0,
    running_commands: 0,
  },
  jobs: { newest_seen_at: hoursAgo(2), newest_posted_at: hoursAgo(5) },
  boards: { total: 100, unverified_11d: 0, unverified_14d: 0 },
};

describe('health readings', () => {
  it('reports everything OK for a healthy system', () => {
    const levels = getHealthReadings(healthyOverview, NOW).map((reading) => reading.level);
    expect(levels).toEqual(['ok', 'ok', 'ok', 'ok', 'ok']);
  });

  it('flags a failed last run with its step', () => {
    const reading = pipelineReading(
      {
        ...healthyOverview,
        pipeline: {
          ...healthyOverview.pipeline,
          latest_run: { status: 'failed', error_step: 'delete_inactive' },
        },
      },
      NOW
    );
    expect(reading.level).toBe('bad');
    expect(reading.value).toBe('Failed in delete inactive');
  });

  it('escalates an overdue pipeline by age', () => {
    const at = (hours: number) =>
      pipelineReading(
        {
          ...healthyOverview,
          pipeline: { ...healthyOverview.pipeline, last_success_at: hoursAgo(hours) },
        },
        NOW
      ).level;
    expect(at(10)).toBe('ok');
    expect(at(40)).toBe('warn');
    expect(at(80)).toBe('bad');
  });

  it('treats no runs and no active jobs as problems', () => {
    expect(
      pipelineReading(
        { ...healthyOverview, pipeline: { ...healthyOverview.pipeline, latest_run: null } },
        NOW
      ).level
    ).toBe('bad');
    expect(
      freshnessReading(
        { ...healthyOverview, jobs: { newest_seen_at: null, newest_posted_at: null } },
        NOW
      ).level
    ).toBe('bad');
  });

  it('grades unverified boards and links to the filtered list', () => {
    const warn = boardsReading({
      ...healthyOverview,
      boards: { total: 100, unverified_11d: 4, unverified_14d: 0 },
    });
    expect(warn.level).toBe('warn');
    expect(warn.href).toBe('/admin/boards?min_days=11');
    const bad = boardsReading({
      ...healthyOverview,
      boards: { total: 100, unverified_11d: 4, unverified_14d: 1 },
    });
    expect(bad.level).toBe('bad');
    expect(bad.value).toBe('1 unverified 14+ days');
  });

  it('warns about queued runs only when nothing is claiming them', () => {
    const queued = (pending: number, running: number) =>
      queueReading({
        ...healthyOverview,
        pipeline: {
          ...healthyOverview.pipeline,
          pending_commands: pending,
          running_commands: running,
        },
      }).level;
    expect(queued(2, 0)).toBe('warn');
    expect(queued(2, 1)).toBe('ok');
    expect(queued(0, 0)).toBe('ok');
  });

  it('reports maintenance mode as a problem', () => {
    expect(maintenanceReading({ ...healthyOverview, maintenance_enabled: true }).level).toBe('bad');
  });
});

describe('pipeline run results', () => {
  it('groups known counters, sources and leftovers', () => {
    const parsed = parseRunResults(
      JSON.stringify({
        jobs_fetched: 1200,
        jobs_changed: 40,
        classification_errors: 2,
        embeddings_errors: 0,
        sweep_skipped_reason: null,
        ai_steps_skipped: [],
        source_counts: { greenhouse: 900, lever: 300 },
        fetch_error_counts: { lever: 3 },
        source_complete: { greenhouse: true, lever: false },
        sync_id: 'abc',
        brand_new_counter: 7,
      })
    );
    expect(parsed).not.toBeNull();
    const ingest = parsed!.groups.find((group) => group.title === 'Ingest');
    expect(ingest?.metrics.map((metric) => metric.value)).toEqual(['1,200', '40']);
    const enrichment = parsed!.groups.find((group) => group.title === 'Enrichment');
    const errors = enrichment?.metrics.find((metric) => metric.key === 'classification_errors');
    expect(errors?.tone).toBe('problem');
    expect(enrichment?.metrics.find((m) => m.key === 'embeddings_errors')?.tone).toBeUndefined();
    // A null skip reason and an empty skip list are left out.
    expect(parsed!.groups.flatMap((group) => group.metrics.map((m) => m.key))).not.toContain(
      'sweep_skipped_reason'
    );
    expect(parsed!.sources).toEqual([
      { source: 'greenhouse', fetched: 900, errors: null, complete: true },
      { source: 'lever', fetched: 300, errors: 3, complete: false },
    ]);
    expect(parsed!.other).toEqual({ brand_new_counter: 7 });
  });

  it('returns null for missing or malformed results', () => {
    expect(parseRunResults(null)).toBeNull();
    expect(parseRunResults('not json')).toBeNull();
    expect(parseRunResults('[1, 2]')).toBeNull();
  });

  it('works out each step state', () => {
    expect(
      getStepStates({ status: 'running', step_completed: 'ingest', error_step: null })
    ).toEqual({
      ingest: 'done',
      delete_inactive: 'running',
      cleanup: 'pending',
      classify: 'pending',
      embed: 'pending',
    });
    expect(
      getStepStates({ status: 'failed', step_completed: 'cleanup', error_step: 'classify' })
    ).toMatchObject({ cleanup: 'done', classify: 'failed', embed: 'pending' });
    // Completed after cleanup (AI steps skipped): the rest did not run.
    expect(
      getStepStates({ status: 'completed', step_completed: 'cleanup', error_step: null })
    ).toMatchObject({ cleanup: 'done', classify: 'pending' });
    // Legacy completed rows with a retired step count as fully done.
    expect(
      getStepStates({ status: 'completed', step_completed: 'discover', error_step: null }).embed
    ).toBe('done');
  });

  it('never offers delete_inactive as a single step', () => {
    expect(RUNNABLE_STEPS).not.toContain('delete_inactive');
    expect(stepLabel('discover')).toBe('Discover (retired)');
  });
});
