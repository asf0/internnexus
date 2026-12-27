import { describe, expect, it } from 'vitest';
import {
  McpDailyUsageSchema,
  McpToolUsageSchema,
  McpUsageEventsResponseSchema,
  McpUsageStatsSchema,
} from '@/lib/schemas';

describe('MCP usage admin schemas', () => {
  it('parses stats, tool usage, daily usage, and events responses', () => {
    expect(
      McpUsageStatsSchema.parse({
        total_calls: 120,
        calls_today: 12,
        calls_this_week: 45,
        calls_this_month: 100,
        success_rate: 98.5,
        average_duration_ms: 42.3,
        unique_users: 5,
        unique_keys: 7,
        search_count: 80,
        average_search_result_count: 14.2,
      }).success_rate
    ).toBe(98.5);

    expect(
      McpToolUsageSchema.parse({
        tool_name: 'search_jobs',
        total_calls: 80,
        successful_calls: 79,
        failed_calls: 1,
        success_rate: 98.75,
        average_duration_ms: 35.1,
        average_result_count: null,
      }).average_result_count
    ).toBeNull();

    expect(
      McpDailyUsageSchema.parse({
        date: '2026-12-01',
        total_calls: 10,
        successful_calls: 9,
        failed_calls: 1,
        unique_users: 3,
      }).total_calls
    ).toBe(10);

    const events = McpUsageEventsResponseSchema.parse({
      items: [
        {
          id: 'evt-1',
          user_id: null,
          mcp_key_id: null,
          tool_name: 'search_jobs',
          called_at: '2026-12-01T12:00:00Z',
          success: false,
          duration_ms: 15,
          job_id: null,
          result_count: null,
          error_category: 'rate_limited',
          metadata: { query: 'intern' },
        },
      ],
      total: 1,
      page: 1,
      page_size: 50,
      total_pages: 1,
    });
    expect(events.items[0].error_category).toBe('rate_limited');
  });

  it('rejects malformed MCP usage payloads', () => {
    expect(McpUsageStatsSchema.safeParse({ total_calls: 'many' }).success).toBe(false);
    expect(McpUsageEventsResponseSchema.safeParse({ items: [{}] }).success).toBe(false);
  });
});
