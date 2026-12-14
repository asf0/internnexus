/**
 * Pipeline run results arrive as a JSON string (pipeline/runtime/state.py dumps
 * the runner's counters). This turns them into labelled groups for the admin
 * run-detail view, keeping anything unrecognised so nothing is hidden.
 */

/** Must match pipeline/runtime/step_order.py PIPELINE_STEPS. */
export const PIPELINE_STEPS = [
  'ingest',
  'delete_inactive',
  'cleanup',
  'classify',
  'embed',
] as const;
export type PipelineStep = (typeof PIPELINE_STEPS)[number];

/**
 * Steps a queued command may run on its own. `delete_inactive` is excluded:
 * pipeline/runtime/services.py run_selected_step rejects it as a single step.
 */
export const RUNNABLE_STEPS = ['ingest', 'cleanup', 'classify', 'embed'] as const;

export const PIPELINE_STEP_LABELS: Record<string, string> = {
  ingest: 'Ingest',
  delete_inactive: 'Deactivate stale',
  cleanup: 'Clean up',
  classify: 'Classify',
  embed: 'Embed',
  // Retired steps still appear on old runs.
  discover: 'Discover (retired)',
  sync_inactive: 'Sync inactive (retired)',
};

export function stepLabel(step: string | null | undefined): string {
  if (!step) return '—';
  return PIPELINE_STEP_LABELS[step] ?? step.replaceAll('_', ' ');
}

export interface ResultMetric {
  readonly key: string;
  readonly label: string;
  readonly value: string;
  /** Errors and skips are flagged so the view can mark them. */
  readonly tone?: 'problem';
}

export interface ResultGroup {
  readonly title: string;
  readonly metrics: readonly ResultMetric[];
}

export interface SourceResult {
  readonly source: string;
  readonly fetched: number | null;
  readonly errors: number | null;
  readonly complete: boolean | null;
}

export interface ParsedRunResults {
  readonly groups: readonly ResultGroup[];
  readonly sources: readonly SourceResult[];
  readonly other: Readonly<Record<string, unknown>>;
}

const GROUPS: ReadonlyArray<{
  title: string;
  metrics: ReadonlyArray<{ key: string; label: string; problem?: boolean }>;
}> = [
  {
    title: 'Ingest',
    metrics: [
      { key: 'jobs_fetched', label: 'Jobs fetched' },
      { key: 'jobs_changed', label: 'Jobs new or changed' },
      { key: 'stale_jobs_detected', label: 'Stale jobs detected' },
    ],
  },
  {
    title: 'Lifecycle',
    metrics: [
      { key: 'jobs_marked_inactive', label: 'Jobs deactivated' },
      { key: 'boards_retired', label: 'Boards retired' },
      { key: 'orphans_swept', label: 'Orphan jobs swept' },
      { key: 'sweep_skipped_reason', label: 'Sweep skipped because', problem: true },
    ],
  },
  {
    title: 'Enrichment',
    metrics: [
      { key: 'locations_cleaned', label: 'Locations cleaned' },
      { key: 'jobs_classified', label: 'Jobs classified' },
      { key: 'classification_errors', label: 'Classification errors', problem: true },
      { key: 'embeddings_success', label: 'Embeddings created' },
      { key: 'embeddings_errors', label: 'Embedding errors', problem: true },
      { key: 'ai_steps_skipped', label: 'AI steps skipped', problem: true },
    ],
  },
];

const SOURCE_KEYS = new Set(['source_counts', 'fetch_error_counts', 'source_complete']);
const IGNORED_KEYS = new Set(['sync_id']);

function formatValue(value: unknown): string | null {
  if (value === null || value === undefined) return null;
  if (typeof value === 'number') return value.toLocaleString('en-US');
  if (typeof value === 'boolean') return value ? 'Yes' : 'No';
  if (typeof value === 'string') return value || null;
  if (Array.isArray(value)) {
    return value.length === 0 ? null : value.map((item) => String(item)).join(', ');
  }
  return JSON.stringify(value);
}

function isProblem(value: unknown): boolean {
  if (typeof value === 'number') return value > 0;
  if (Array.isArray(value)) return value.length > 0;
  return Boolean(value);
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function asNumber(value: unknown): number | null {
  return typeof value === 'number' ? value : null;
}

export function parseRunResults(raw: string | null | undefined): ParsedRunResults | null {
  if (!raw) return null;
  let data: Record<string, unknown>;
  try {
    const parsed: unknown = JSON.parse(raw);
    if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return null;
    data = parsed as Record<string, unknown>;
  } catch {
    return null;
  }

  const known = new Set<string>([...SOURCE_KEYS, ...IGNORED_KEYS]);
  const groups: ResultGroup[] = [];
  for (const group of GROUPS) {
    const metrics: ResultMetric[] = [];
    for (const metric of group.metrics) {
      known.add(metric.key);
      if (!(metric.key in data)) continue;
      const value = data[metric.key];
      const formatted = formatValue(value);
      // A null skip reason or an empty skip list means "nothing happened": leave it out.
      if (formatted === null) continue;
      metrics.push({
        key: metric.key,
        label: metric.label,
        value: formatted,
        tone: metric.problem && isProblem(value) ? 'problem' : undefined,
      });
    }
    if (metrics.length > 0) groups.push({ title: group.title, metrics });
  }

  const counts = asRecord(data.source_counts);
  const errors = asRecord(data.fetch_error_counts);
  const complete = asRecord(data.source_complete);
  const sourceNames = new Set([
    ...Object.keys(counts),
    ...Object.keys(errors),
    ...Object.keys(complete),
  ]);
  const sources: SourceResult[] = [...sourceNames]
    .map((source) => ({
      source,
      fetched: asNumber(counts[source]),
      errors: asNumber(errors[source]),
      complete: typeof complete[source] === 'boolean' ? (complete[source] as boolean) : null,
    }))
    .sort((a, b) => (b.fetched ?? 0) - (a.fetched ?? 0));

  const other: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(data)) {
    if (!known.has(key)) other[key] = value;
  }

  return { groups, sources, other };
}

export type StepState = 'done' | 'failed' | 'running' | 'pending';

/**
 * Where each step stands for a run. `step_completed` is the last finished step;
 * a failed run names the step that failed in `error_step`.
 */
export function getStepStates(run: {
  readonly status: string;
  readonly step_completed: string | null;
  readonly error_step: string | null;
}): Record<PipelineStep, StepState> {
  const completedIndex = run.step_completed
    ? PIPELINE_STEPS.indexOf(run.step_completed as PipelineStep)
    : -1;
  const failedIndex = run.error_step ? PIPELINE_STEPS.indexOf(run.error_step as PipelineStep) : -1;
  const states = {} as Record<PipelineStep, StepState>;
  PIPELINE_STEPS.forEach((step, index) => {
    // A completed run with no recognised step (legacy rows) is shown fully done;
    // otherwise steps after the last completed one did not run (e.g. AI steps skipped).
    if (index <= completedIndex || (run.status === 'completed' && completedIndex < 0))
      states[step] = 'done';
    else if (
      run.status === 'failed' &&
      (index === failedIndex || (failedIndex < 0 && index === completedIndex + 1))
    )
      states[step] = 'failed';
    else if (run.status === 'running' && index === completedIndex + 1) states[step] = 'running';
    else states[step] = 'pending';
  });
  return states;
}
