import type { z } from 'zod';
import type {
  McpDailyUsageSchema,
  McpToolUsageSchema,
  McpUsageEventSchema,
  McpUsageEventsResponseSchema,
  McpUsageStatsSchema,
} from '@/lib/schemas';

export type McpUsageStats = z.infer<typeof McpUsageStatsSchema>;
export type McpToolUsage = z.infer<typeof McpToolUsageSchema>;
export type McpDailyUsage = z.infer<typeof McpDailyUsageSchema>;
export type McpUsageEvent = z.infer<typeof McpUsageEventSchema>;
export type McpUsageEventsResponse = z.infer<typeof McpUsageEventsResponseSchema>;
