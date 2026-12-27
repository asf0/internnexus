import type { z } from 'zod';
import type {
  AdminBoardSchema,
  AdminDailyActivitySchema,
  AdminJobSchema,
  AdminMcpKeySchema,
  AdminOverviewSchema,
  AdminUserSchema,
  AuditLogEntrySchema,
  AuditLogFacetsSchema,
  BoardSourceStatsSchema,
  BoardStatsSchema,
  ClicksByUserSchema,
  DayClickStatsSchema,
  HourlyClicksSchema,
  MaintenanceStatusSchema,
  PipelineCommandSchema,
  PipelineRunSchema,
  PipelineRunsListResponseSchema,
  PipelineStatsSchema,
  TopJobByClicksSchema,
  UserClickSchema,
} from '@/lib/schemas';

export type AdminJob = z.infer<typeof AdminJobSchema>;
export type AdminUser = z.infer<typeof AdminUserSchema>;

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

export type UserClick = z.infer<typeof UserClickSchema>;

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

export type ClicksByUser = z.infer<typeof ClicksByUserSchema>;
export type HourlyClicks = z.infer<typeof HourlyClicksSchema>;
export type TopJobByClicks = z.infer<typeof TopJobByClicksSchema>;
export type DayClickStats = z.infer<typeof DayClickStatsSchema>;
export type AdminMaintenanceStatus = Readonly<z.infer<typeof MaintenanceStatusSchema>>;

export type AdminOverview = z.infer<typeof AdminOverviewSchema>;
export type AdminDailyActivity = z.infer<typeof AdminDailyActivitySchema>;
export type BoardStats = z.infer<typeof BoardStatsSchema>;
export type BoardSourceStats = z.infer<typeof BoardSourceStatsSchema>;
export type AdminBoard = z.infer<typeof AdminBoardSchema>;
export type PipelineCommand = z.infer<typeof PipelineCommandSchema>;
export type PipelineRun = z.infer<typeof PipelineRunSchema>;
export type PipelineStats = z.infer<typeof PipelineStatsSchema>;
export type PipelineRunsListResponse = z.infer<typeof PipelineRunsListResponseSchema>;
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
