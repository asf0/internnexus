import type { z } from 'zod';
import type {
  AdminBoardSchema,
  AdminDailyActivitySchema,
  AdminMcpKeySchema,
  AdminOverviewSchema,
  AuditLogEntrySchema,
  AuditLogFacetsSchema,
  BoardSourceStatsSchema,
  BoardStatsSchema,
  PipelineCommandSchema,
} from '@/lib/schemas';

export interface AdminJob {
  id: string;
  source: string;
  title: string;
  company: string;
  location: string;
  city: string | null;
  state: string | null;
  country: string | null;
  apply_url: string;
  description_html: string;
  description_truncated: boolean;
  job_category: string | null;
  job_type: string | null;
  work_mode: string | null;
  posted_at: string | null;
  is_active: boolean;
  click_count: number;
  created_at: string | null;
}

export interface AdminUser {
  id: string;
  email: string;
  name: string | null;
  is_active: boolean;
  created_at: string;
  admin_role: string | null;
  provider: string | null;
  notes: string | null;
}

export interface PaginatedResponse<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
  total_pages?: number;
}

export interface JobsListParams {
  page?: number;
  pageSize?: number;
  search?: string;
  company?: string;
  category?: string;
  isActive?: boolean;
  source?: string;
  jobType?: string;
  workMode?: string;
  sortBy?: string;
  sortOrder?: 'asc' | 'desc';
}

export interface UsersListParams {
  page?: number;
  pageSize?: number;
  search?: string;
  isAdmin?: boolean;
  sortBy?: string;
  sortOrder?: 'asc' | 'desc';
}

export interface UserClick {
  id: string;
  job_id: string;
  job_title: string;
  company: string;
  apply_url: string | null;
  clicked_at: string;
  utm_source: string;
  utm_medium: string | null;
  utm_campaign: string | null;
}

export interface CreateJobRequest {
  title: string;
  company: string;
  location: string;
  apply_url: string;
  description_text: string;
  job_category?: string;
  job_type?: string;
  work_mode?: string;
  posted_at?: string;
}

export interface ClicksByUser {
  user_id: string | null;
  email: string | null;
  name: string | null;
  click_count: number;
}

export interface HourlyClicks {
  hour: number;
  clicks: number;
}

export interface TopJobByClicks {
  job_id: string;
  title: string;
  company: string;
  apply_url: string | null;
  click_count: number;
}

export interface DayClickStats {
  date: string;
  total_clicks: number;
  unique_jobs: number;
  unique_users: number;
  anonymous_clicks: number;
  clicks_by_hour: HourlyClicks[];
  top_jobs: TopJobByClicks[];
}

export interface AdminMaintenanceStatus {
  readonly enabled: boolean;
  readonly message?: string | null;
  readonly updated_at?: string | null;
}

export type AdminOverview = z.infer<typeof AdminOverviewSchema>;
export type AdminDailyActivity = z.infer<typeof AdminDailyActivitySchema>;
export type BoardStats = z.infer<typeof BoardStatsSchema>;
export type BoardSourceStats = z.infer<typeof BoardSourceStatsSchema>;
export type AdminBoard = z.infer<typeof AdminBoardSchema>;
export type PipelineCommand = z.infer<typeof PipelineCommandSchema>;
export type AuditLogEntry = z.infer<typeof AuditLogEntrySchema>;
export type AuditLogFacets = z.infer<typeof AuditLogFacetsSchema>;
export type AdminMcpKey = z.infer<typeof AdminMcpKeySchema>;

export interface PipelineTriggerRequest {
  step: string | null;
  dry_run: boolean;
  process_all: boolean;
  test_mode: boolean;
  limit: number | null;
}
