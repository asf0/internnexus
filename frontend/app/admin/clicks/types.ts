import type { z } from 'zod';
import type {
  ClickByDaySchema,
  ClickStatsSchema,
  ClicksByUserSchema,
  ClicksListResponseSchema,
  JobClickSchema,
} from '@/lib/schemas';

export type ClickStats = z.infer<typeof ClickStatsSchema>;
export type ClickByDay = z.infer<typeof ClickByDaySchema>;
export type JobClick = z.infer<typeof JobClickSchema>;
export type ClicksByUser = z.infer<typeof ClicksByUserSchema>;
export type ClicksListResponse = z.infer<typeof ClicksListResponseSchema>;
