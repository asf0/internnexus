// Job-related types
import type { z } from 'zod';
import type {
  FacetItemSchema,
  JobDetailSchema,
  JobListResponseSchema,
  JobSummarySchema,
  MatchFacetsResponseSchema,
  MatchResponseSchema,
  MatchResultSchema,
} from '../schemas';

export type JobSummary = z.infer<typeof JobSummarySchema>;
export type JobDetail = z.infer<typeof JobDetailSchema>;

export interface JobFilters {
  page?: number;
  page_size?: number;
  search?: string;
  company?: string;
  location?: string;
  category?: string;
  job_type?: string;
  work_mode?: string;
  posted_within?: string;
  saved_only?: string;
}

export interface LocationItem {
  value: string;
  label: string;
  count: number;
  type: 'country' | 'state' | 'city';
  country?: string | null;
  state?: string | null;
  children?: LocationItem[] | null;
}

export type JobListResponse = z.infer<typeof JobListResponseSchema>;
export type MatchResult = z.infer<typeof MatchResultSchema>;
export type MatchErrorCode = 'unauthorized' | 'match_expired';
export type MatchResponse = z.infer<typeof MatchResponseSchema> & {
  /** Machine-readable failure reason; set alongside `error` by match actions. */
  code?: MatchErrorCode;
};
export type FacetItem = z.infer<typeof FacetItemSchema>;
export type MatchFacetsResponse = z.infer<typeof MatchFacetsResponseSchema>;
