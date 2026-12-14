import 'server-only';
import { cache } from 'react';
import { fetchJobs, fetchLocations } from '@/lib/api';
import { HUB_JOBS_PER_PAGE, HUB_SAMPLE_SIZE } from '@/lib/hub-content';
import type { JobFilters, JobListResponse, LocationItem } from '@/lib/types/job';

export interface HubData {
  list: JobListResponse;
  /** Up to HUB_SAMPLE_SIZE openings for the breakdown. */
  sample: JobListResponse['items'];
  locations: LocationItem[];
  totalPages: number;
}

/**
 * Everything a hub render needs, memoised per request so `generateMetadata`
 * and the page share one set of backend calls. Page 1 reuses the sample as
 * the list, so a hub costs two uncached backend calls on page 1 (jobs +
 * locations) and three on deeper pages (list, sample, locations).
 */
export const loadHub = cache(
  async (facet: 'company' | 'category', value: string, page: number): Promise<HubData> => {
    const filter: JobFilters = { [facet]: value };
    const [sampleResponse, locations, pageResponse] = await Promise.all([
      fetchJobs({ ...filter, page: 1, page_size: HUB_SAMPLE_SIZE }),
      fetchLocations(filter).catch(() => []),
      page > 1 ? fetchJobs({ ...filter, page, page_size: HUB_JOBS_PER_PAGE }) : null,
    ]);
    const list: JobListResponse = pageResponse ?? {
      ...sampleResponse,
      items: sampleResponse.items.slice(0, HUB_JOBS_PER_PAGE),
      page_size: HUB_JOBS_PER_PAGE,
    };
    return {
      list,
      sample: sampleResponse.items,
      locations,
      totalPages: Math.max(1, Math.ceil(sampleResponse.total / HUB_JOBS_PER_PAGE)),
    };
  }
);
