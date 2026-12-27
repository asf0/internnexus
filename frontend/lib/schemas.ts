import { z } from 'zod';
import type { LocationItem } from './types/job';

// ============================================================================
// Job schemas
// ============================================================================

export const JobSummarySchema = z.object({
  id: z.string(),
  source: z.string(),
  title: z.string(),
  company: z.string(),
  location: z.string(),
  city: z.string().nullable(),
  state: z.string().nullable(),
  country: z.string().nullable(),
  apply_url: z.string(),
  job_category: z.string().nullable(),
  job_type: z.string().nullable(),
  work_mode: z.string().nullable(),
  posted_at: z.string().nullable(),
  is_active: z.boolean(),
});

export const JobDetailSchema = JobSummarySchema.extend({
  description_html: z.string(),
  description_truncated: z.boolean().default(false),
});

export const JobListResponseSchema = z.object({
  items: z.array(JobSummarySchema),
  total: z.number(),
  page: z.number(),
  page_size: z.number(),
});

export const SitemapJobListResponseSchema = z.object({
  items: z.array(
    z.object({
      id: z.string(),
      posted_at: z.string().nullable(),
    })
  ),
  total: z.number(),
});

export const LocationItemSchema: z.ZodType<LocationItem> = z.lazy(() =>
  z.object({
    value: z.string(),
    label: z.string(),
    count: z.number(),
    type: z.enum(['country', 'state', 'city']),
    country: z.string().nullable().optional(),
    state: z.string().nullable().optional(),
    children: z.array(LocationItemSchema).nullable().optional(),
  })
);

export const FacetItemSchema = z.object({
  value: z.string(),
  label: z.string(),
  count: z.number(),
});

export const MatchResultSchema = z.object({
  job_id: z.string(),
  score: z.number(),
  match_percentage: z.number(),
  title: z.string(),
  company: z.string(),
  location: z.string(),
  apply_url: z.string(),
  city: z.string().nullable().optional(),
  state: z.string().nullable().optional(),
  country: z.string().nullable().optional(),
  job_category: z.string().nullable().optional(),
  job_type: z.string().nullable().optional(),
  work_mode: z.string().nullable().optional(),
  posted_at: z.string().nullable().optional(),
  score_breakdown: z
    .object({
      semantic: z.number(),
      skill_title: z.number(),
      work_mode: z.number(),
      recency: z.number(),
      final: z.number(),
    })
    .nullable()
    .optional(),
});

export const MatchResponseSchema = z.object({
  matches: z.array(MatchResultSchema),
  total: z.number(),
  session_id: z.string(),
  page: z.number(),
  page_size: z.number(),
  total_pages: z.number(),
  reused_from_cache: z.boolean().optional(),
  error: z.string().optional(),
});

export const MatchFacetsResponseSchema = z.object({
  companies: z.array(FacetItemSchema),
  categories: z.array(FacetItemSchema),
  job_types: z.array(FacetItemSchema),
  work_modes: z.array(FacetItemSchema),
  locations: z.array(LocationItemSchema),
  total_matches: z.number(),
});

// ============================================================================
// User schemas
// ============================================================================

export const UserProfileSchema = z.object({
  id: z.string(),
  email: z.string(),
  name: z.string().nullable(),
  image: z.string().nullable(),
  created_at: z.string(),
  bio: z.string().nullable(),
  phone: z.string().nullable(),
  location: z.string().nullable(),
  job_title: z.string().nullable(),
  company: z.string().nullable(),
  industry: z.string().nullable(),
  skills: z.array(z.string()),
  linkedin_url: z.string().nullable(),
  portfolio_url: z.string().nullable(),
  preferred_locations: z.array(z.string()),
});

export const UserResumeSchema = z.object({
  id: z.string(),
  file_name: z.string(),
  file_hash: z.string(),
  content_hash: z.string().nullable(),
  status: z.string(),
  has_embedding: z.boolean(),
  embedding_model: z.string().nullable(),
  embedding_dim: z.number().nullable(),
  last_embedded_at: z.string().nullable(),
  embedding_error: z.string().nullable(),
  uploaded_at: z.string(),
  updated_at: z.string(),
});

export const NotificationItemSchema = z.object({
  id: z.string(),
  type: z.string(),
  payload: z.record(z.string(), z.unknown()),
  is_read: z.boolean(),
  created_at: z.string(),
  read_at: z.string().nullable(),
});

export const SavedJobRecordSchema = z.object({
  id: z.string(),
  job_id: z.string(),
  created_at: z.string(),
  job: JobSummarySchema,
});

export const UnreadCountResponseSchema = z.object({
  unread_count: z.number(),
});

export const HomeStateSchema = z.object({
  unread_count: z.number(),
  saved_job_ids: z.array(z.string()),
  applied_job_ids: z.array(z.string()),
});

export const MCPApiKeySchema = z.object({
  id: z.string(),
  name: z.string(),
  key_prefix: z.string(),
  created_at: z.string(),
  expires_at: z.string(),
  last_used_at: z.string().nullable(),
  revoked_at: z.string().nullable(),
});

export const CreatedMCPApiKeySchema = MCPApiKeySchema.extend({ secret: z.string() });

// ============================================================================
// Admin schemas
// ============================================================================

export const AdminJobSchema = JobDetailSchema.extend({
  click_count: z.number(),
  created_at: z.string().nullable(),
});

export const AdminUserSchema = z.object({
  id: z.string(),
  email: z.string(),
  name: z.string().nullable(),
  is_active: z.boolean(),
  created_at: z.string(),
  admin_role: z.string().nullable(),
  provider: z.string().nullable(),
  notes: z.string().nullable(),
});

export function PaginatedResponseSchema<T>(itemSchema: z.ZodSchema<T>) {
  return z.object({
    items: z.array(itemSchema),
    total: z.number(),
    page: z.number(),
    page_size: z.number(),
    total_pages: z.number().optional(),
  });
}

export const UserClickSchema = z.object({
  id: z.string(),
  job_id: z.string(),
  job_title: z.string(),
  company: z.string(),
  apply_url: z.string().nullable(),
  clicked_at: z.string(),
  utm_source: z.string(),
  utm_medium: z.string().nullable(),
  utm_campaign: z.string().nullable(),
});

export const ClicksByUserSchema = z.object({
  user_id: z.string().nullable(),
  email: z.string().nullable(),
  name: z.string().nullable(),
  click_count: z.number(),
});

export const HourlyClicksSchema = z.object({
  hour: z.number(),
  clicks: z.number(),
});

export const TopJobByClicksSchema = z.object({
  job_id: z.string(),
  title: z.string(),
  company: z.string(),
  apply_url: z.string().nullable(),
  click_count: z.number(),
});

export const DayClickStatsSchema = z.object({
  date: z.string(),
  total_clicks: z.number(),
  unique_jobs: z.number(),
  unique_users: z.number(),
  anonymous_clicks: z.number(),
  clicks_by_hour: z.array(HourlyClicksSchema),
  top_jobs: z.array(TopJobByClicksSchema),
});

export const BulkActionResponseSchema = z.object({
  affected_count: z.number(),
  action: z.string(),
});

export const CurrentAdminInfoSchema = z.object({
  id: z.string(),
  role: z.enum(['admin', 'super_admin']),
});

// ============================================================================
// Job click schema
// ============================================================================

export const ClickResponseSchema = z.object({
  apply_url: z.string(),
  job_id: z.string(),
});

// ============================================================================
// Admin dashboard / stats schemas
// ============================================================================

export const JobStatsSchema = z.object({
  total_jobs: z.number(),
  active_jobs: z.number(),
  total_companies: z.number(),
  jobs_by_category: z.record(z.string(), z.number()),
});

const ClickBreakdownItemSchema = z.object({
  value: z.string(),
  click_count: z.number(),
});

export const ClickStatsSchema = z.object({
  total_clicks: z.number(),
  clicks_today: z.number(),
  clicks_this_week: z.number(),
  clicks_this_month: z.number(),
  authenticated_clicks_total: z.number(),
  anonymous_clicks_total: z.number(),
  unique_users_total: z.number(),
  unique_jobs_total: z.number(),
  clicks_last_24h: z.number(),
  avg_clicks_per_day_30d: z.number(),
  top_sources: z.array(ClickBreakdownItemSchema),
  top_mediums: z.array(ClickBreakdownItemSchema),
  top_campaigns: z.array(ClickBreakdownItemSchema),
  clicks_by_hour_today: z.array(HourlyClicksSchema),
  daily_breakdown_14d: z.array(
    z.object({
      date: z.string(),
      clicks: z.number(),
      unique_users: z.number(),
    })
  ),
  top_jobs: z.array(
    z.object({
      job_id: z.string(),
      title: z.string(),
      company: z.string(),
      click_count: z.number(),
    })
  ),
});

export const ClickByDaySchema = z.object({
  date: z.string(),
  clicks: z.number(),
  unique_users: z.number().optional(),
  unique_jobs: z.number().optional(),
});

export const ClickByDayArraySchema = z.array(ClickByDaySchema);

export const JobClickSchema = z.object({
  id: z.string(),
  job_id: z.string(),
  job_title: z.string(),
  company: z.string(),
  user_id: z.string().nullable(),
  user_email: z.string().nullable(),
  user_name: z.string().nullable(),
  clicked_at: z.string(),
  utm_source: z.string(),
  utm_medium: z.string().nullable(),
  utm_campaign: z.string().nullable(),
  apply_url: z.string().nullable(),
});

export const ClicksListResponseSchema = z.object({
  items: z.array(JobClickSchema),
  total: z.number(),
  page: z.number(),
  page_size: z.number(),
  total_pages: z.number(),
});

export const MaintenanceStatusSchema = z.object({
  enabled: z.boolean(),
  message: z.string().nullable().optional(),
  updated_at: z.string().nullable().optional(),
});

export const PipelineStatsSchema = z.object({
  total_runs: z.number(),
  completed: z.number(),
  failed: z.number(),
  running: z.number(),
  last_success: z.string().nullable(),
  last_failure: z.string().nullable(),
});

export const PipelineRunSchema = z.object({
  id: z.string(),
  status: z.string(),
  step_completed: z.string().nullable(),
  error_message: z.string().nullable(),
  error_step: z.string().nullable(),
  started_at: z.string(),
  completed_at: z.string().nullable(),
  results: z.string().nullable(),
});

export const PipelineRunsListResponseSchema = z.object({
  items: z.array(PipelineRunSchema),
  total: z.number(),
  page: z.number(),
  page_size: z.number(),
  total_pages: z.number(),
});

// ============================================================================
// Admin overview, boards, pipeline commands, audit log, MCP keys
// ============================================================================

export const AdminOverviewSchema = z.object({
  generated_at: z.string(),
  maintenance_enabled: z.boolean(),
  pipeline: z.object({
    latest_run: PipelineRunSchema.nullable(),
    last_success_at: z.string().nullable(),
    pending_commands: z.number(),
    running_commands: z.number(),
  }),
  jobs: z.object({
    total: z.number(),
    active: z.number(),
    companies: z.number(),
    newest_seen_at: z.string().nullable(),
    newest_posted_at: z.string().nullable(),
  }),
  boards: z.object({
    total: z.number(),
    unverified_11d: z.number(),
    unverified_14d: z.number(),
  }),
  users: z.object({
    total: z.number(),
    new_7d: z.number(),
    new_prev_7d: z.number(),
  }),
  clicks: z.object({
    last_7d: z.number(),
    prev_7d: z.number(),
  }),
  mcp: z.object({
    calls_7d: z.number(),
    calls_prev_7d: z.number(),
    success_rate_7d: z.number().nullable(),
  }),
});

export const AdminDailyActivitySchema = z.array(
  z.object({
    date: z.string(),
    clicks: z.number(),
    signups: z.number(),
    mcp_calls: z.number(),
  })
);

export const BoardSourceStatsSchema = z.object({
  source: z.string(),
  boards: z.number(),
  jobs_listed: z.number(),
  active_jobs: z.number(),
  unverified_11d: z.number(),
  unverified_14d: z.number(),
  last_verified_at: z.string().nullable(),
});

export const BoardStatsSchema = z.object({
  total_boards: z.number(),
  sources: z.array(BoardSourceStatsSchema),
});

export const AdminBoardSchema = z.object({
  source: z.string(),
  company_slug: z.string(),
  job_count: z.number(),
  last_verified_at: z.string(),
  changed_at: z.string(),
  days_since_verified: z.number(),
});

export const PipelineCommandSchema = z.object({
  id: z.string(),
  status: z.string(),
  step: z.string().nullable(),
  dry_run: z.boolean(),
  process_all: z.boolean(),
  test_mode: z.boolean(),
  limit: z.number().nullable(),
  requested_by: z.string().nullable(),
  requested_by_email: z.string().nullable().optional(),
  run_id: z.string().nullable(),
  error_message: z.string().nullable(),
  result: z.record(z.string(), z.unknown()).nullable(),
  created_at: z.string(),
  started_at: z.string().nullable(),
  completed_at: z.string().nullable(),
});

export const AuditLogEntrySchema = z.object({
  id: z.string(),
  actor_user_id: z.string().nullable(),
  actor_email: z.string().nullable(),
  action: z.string(),
  target_type: z.string(),
  target_id: z.string().nullable(),
  metadata: z.record(z.string(), z.unknown()),
  created_at: z.string(),
});

export const AuditLogFacetsSchema = z.object({
  actions: z.array(z.string()),
  target_types: z.array(z.string()),
});

export const AdminMcpKeySchema = z.object({
  id: z.string(),
  name: z.string(),
  key_prefix: z.string(),
  user_id: z.string(),
  user_email: z.string(),
  user_name: z.string().nullable(),
  created_at: z.string(),
  expires_at: z.string(),
  last_used_at: z.string().nullable(),
  revoked_at: z.string().nullable(),
  status: z.enum(['active', 'revoked', 'expired']),
  calls_30d: z.number(),
  failed_30d: z.number(),
});

export const McpUsageStatsSchema = z.object({
  total_calls: z.number(),
  calls_today: z.number(),
  calls_this_week: z.number(),
  calls_this_month: z.number(),
  success_rate: z.number(),
  average_duration_ms: z.number(),
  unique_users: z.number(),
  unique_keys: z.number(),
  search_count: z.number(),
  average_search_result_count: z.number(),
});

export const McpToolUsageSchema = z.object({
  tool_name: z.string(),
  total_calls: z.number(),
  successful_calls: z.number(),
  failed_calls: z.number(),
  success_rate: z.number(),
  average_duration_ms: z.number(),
  average_result_count: z.number().nullable(),
});

export const McpDailyUsageSchema = z.object({
  date: z.string(),
  total_calls: z.number(),
  successful_calls: z.number(),
  failed_calls: z.number(),
  unique_users: z.number(),
});

export const McpUsageEventSchema = z.object({
  id: z.string(),
  user_id: z.string().nullable(),
  mcp_key_id: z.string().nullable(),
  user_email: z.string().nullable().optional(),
  mcp_key_name: z.string().nullable().optional(),
  mcp_key_prefix: z.string().nullable().optional(),
  tool_name: z.string(),
  called_at: z.string(),
  success: z.boolean(),
  duration_ms: z.number(),
  job_id: z.string().nullable(),
  result_count: z.number().nullable(),
  error_category: z.string().nullable(),
  metadata: z.record(z.string(), z.unknown()),
});

export const McpUsageEventsResponseSchema = z.object({
  items: z.array(McpUsageEventSchema),
  total: z.number(),
  page: z.number(),
  page_size: z.number(),
  total_pages: z.number(),
});
