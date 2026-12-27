'use server';

import { DayClickStatsSchema } from '@/lib/schemas';
import { fetchAdminEndpoint } from '@/lib/admin-api';
import { isIsoDate } from '@/lib/utils';
import type { DayClickStats } from './types';

export async function fetchDayClickStats(
  date: string
): Promise<{ data?: DayClickStats; error?: string }> {
  if (!isIsoDate(date)) return { error: 'Invalid date' };
  return fetchAdminEndpoint<DayClickStats>(
    `/admin/clicks/date/${encodeURIComponent(date)}`,
    { cache: 'no-store' },
    DayClickStatsSchema,
    'Failed to fetch day click stats'
  );
}
