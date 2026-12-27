'use server';

import {
  AdminJobSchema,
  BulkActionResponseSchema,
  CreateJobResponseSchema,
  JobStatsSchema,
  PaginatedResponseSchema,
} from '@/lib/schemas';
import { fetchAdminEndpoint } from '@/lib/admin-api';
import { isUuid } from '@/lib/utils';
import type { AdminJob, CreateJobRequest, JobsListParams, PaginatedResponse } from './types';

function buildJobsQueryParams(params: JobsListParams): URLSearchParams {
  const searchParams = new URLSearchParams();
  searchParams.set('page', String(params.page || 1));
  searchParams.set('page_size', String(params.pageSize || 20));

  if (params.search) searchParams.set('search', params.search);
  if (params.company) searchParams.set('company', params.company);
  if (params.category) searchParams.set('category', params.category);
  if (params.isActive !== undefined) searchParams.set('is_active', String(params.isActive));
  if (params.source) searchParams.set('source', params.source);
  if (params.jobType) searchParams.set('job_type', params.jobType);
  if (params.workMode) searchParams.set('work_mode', params.workMode);
  if (params.sortBy) {
    searchParams.set('sort_by', params.sortBy);
    searchParams.set('sort_order', params.sortOrder || 'desc');
  }

  return searchParams;
}

export async function fetchJobs(params: JobsListParams = {}) {
  return fetchAdminEndpoint<PaginatedResponse<AdminJob>>(
    `/admin/jobs?${buildJobsQueryParams(params).toString()}`,
    { cache: 'no-store' },
    PaginatedResponseSchema(AdminJobSchema),
    'Failed to fetch jobs'
  );
}

export async function fetchJob(jobId: string) {
  if (!isUuid(jobId)) return { error: 'Job not found', status: 404 };
  return fetchAdminEndpoint<AdminJob>(
    `/admin/jobs/${jobId}`,
    { cache: 'no-store' },
    AdminJobSchema,
    'Failed to fetch job'
  );
}

export async function updateJob(
  jobId: string,
  data: Record<string, unknown>
): Promise<{ data?: AdminJob; error?: string }> {
  if (!isUuid(jobId)) return { error: 'Job not found' };
  return fetchAdminEndpoint<AdminJob>(
    `/admin/jobs/${jobId}`,
    {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(data),
    },
    AdminJobSchema,
    'Failed to update job'
  );
}

export async function deactivateJob(jobId: string): Promise<{ success: boolean; error?: string }> {
  if (!isUuid(jobId)) return { success: false, error: 'Job not found' };
  const result = await fetchAdminEndpoint<unknown>(
    `/admin/jobs/${jobId}`,
    { method: 'DELETE' },
    undefined,
    'Failed to deactivate job'
  );
  if ('error' in result) return { success: false, error: result.error };
  return { success: true };
}

export async function createJob(
  jobData: CreateJobRequest
): Promise<{ data?: AdminJob; error?: string }> {
  return fetchAdminEndpoint<AdminJob>(
    '/admin/jobs',
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(jobData),
    },
    CreateJobResponseSchema,
    'Failed to create job'
  );
}

export async function hardDeleteJob(jobId: string): Promise<{ success: boolean; error?: string }> {
  if (!isUuid(jobId)) return { success: false, error: 'Job not found' };
  const result = await fetchAdminEndpoint<unknown>(
    `/admin/jobs/${jobId}/hard`,
    { method: 'DELETE' },
    undefined,
    'Failed to delete job'
  );
  if ('error' in result) return { success: false, error: result.error };
  return { success: true };
}

export async function bulkJobAction(
  jobIds: string[],
  action: 'activate' | 'deactivate'
): Promise<{ data?: { affected_count: number; action: string }; error?: string }> {
  return fetchAdminEndpoint<{ affected_count: number; action: string }>(
    '/admin/jobs/bulk',
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ job_ids: jobIds, action }),
    },
    BulkActionResponseSchema,
    'Failed to perform bulk action'
  );
}

/** Category names for the jobs filter, most jobs first. */
export async function fetchJobCategories(): Promise<{ data?: string[]; error?: string }> {
  const result = await fetchAdminEndpoint(
    '/admin/jobs/stats',
    { cache: 'no-store' },
    JobStatsSchema,
    'Failed to fetch job categories'
  );
  if (!result.data) return { error: result.error };
  return {
    data: Object.entries(result.data.jobs_by_category)
      .sort((a, b) => b[1] - a[1])
      .map(([category]) => category),
  };
}
