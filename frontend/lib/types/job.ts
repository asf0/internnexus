// Job-related types

export interface JobSummary {
  id: string;
  source: string;
  title: string;
  company: string;
  location: string;
  city: string | null;
  state: string | null;
  country: string | null;
  apply_url: string;
  job_category: string | null;
  job_type: string | null;
  work_mode: string | null;
  posted_at: string | null;
  is_active: boolean;
}

export interface JobDetail extends JobSummary {
  description_html: string;
  description_truncated: boolean;
}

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
  match_ids?: string;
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

export interface JobListResponse {
  items: JobSummary[];
  total: number;
  page: number;
  page_size: number;
}

export interface MatchResult {
  job_id: string;
  score: number;
  match_percentage: number;
  title: string;
  company: string;
  location: string;
  apply_url: string;
  city?: string | null;
  state?: string | null;
  country?: string | null;
  job_category?: string | null;
  job_type?: string | null;
  work_mode?: string | null;
  posted_at?: string | null;
  score_breakdown?: {
    semantic: number;
    skill_title: number;
    work_mode: number;
    recency: number;
    final: number;
  } | null;
}

export interface MatchResponse {
  matches: MatchResult[];
  total: number;
  session_id: string;
  page: number;
  page_size: number;
  total_pages: number;
  reused_from_cache?: boolean;
  error?: string;
  /** Machine-readable failure reason; set alongside `error` by match actions. */
  code?: MatchErrorCode;
}

export type MatchErrorCode = 'unauthorized' | 'match_expired';

export interface MatchPageRequest {
  session_id: string;
  page?: number;
  page_size?: number;
  search?: string;
  company?: string;
  location?: string;
  category?: string;
  job_type?: string;
  work_mode?: string;
  posted_within?: string;
}

export interface FacetItem {
  value: string;
  label: string;
  count: number;
}

export interface MatchFacetsResponse {
  companies: FacetItem[];
  categories: FacetItem[];
  job_types: FacetItem[];
  work_modes: FacetItem[];
  locations: LocationItem[];
  total_matches: number;
}
