/** Sort keys `GET /admin/boards` accepts. */
export const BOARD_SORT_KEYS: readonly string[] = [
  'last_verified_at',
  'job_count',
  'company_slug',
  'changed_at',
];

/**
 * The pipeline retires a board unverified for `sync.board_stale_days` (14 by
 * default, pipeline/pipeline.yaml) that also missed recent completed runs.
 */
export const RETIRE_AFTER_DAYS = 14;
export const WARN_AFTER_DAYS = 3;

export const UNVERIFIED_OPTIONS: ReadonlyArray<{ value: string; label: string }> = [
  { value: '', label: 'Any age' },
  { value: '1', label: '1+ days' },
  { value: '3', label: '3+ days' },
  { value: '7', label: '7+ days' },
  { value: '14', label: '14+ days' },
];

export interface BoardsFilters {
  readonly search: string;
  readonly source: string;
  readonly minDays: string;
  readonly sortBy: string;
  readonly sortOrder: 'asc' | 'desc';
  readonly page: number;
}
