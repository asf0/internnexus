import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import McpUsageClient from '@/app/admin/agent-usage/McpUsageClient';

const stats = {
  total_calls: 120,
  calls_today: 12,
  calls_this_week: 48,
  calls_this_month: 100,
  success_rate: 97.5,
  average_duration_ms: 18.4,
  unique_users: 8,
  unique_keys: 10,
  search_count: 42,
  average_search_result_count: 13.2,
};

const filters = { tool: '', status: '', dateFrom: '', dateTo: '', page: 1 };

afterEach(cleanup);

describe('McpUsageClient', () => {
  it('renders summaries, breakdowns, filters, and recent events', () => {
    render(
      <McpUsageClient
        stats={stats}
        tools={[
          {
            tool_name: 'search_jobs',
            total_calls: 42,
            successful_calls: 40,
            failed_calls: 2,
            success_rate: 95.2,
            average_duration_ms: 21,
            average_result_count: 13.2,
          },
        ]}
        daily={[
          {
            date: '2026-07-14',
            total_calls: 12,
            successful_calls: 11,
            failed_calls: 1,
            unique_users: 4,
          },
        ]}
        events={{
          items: [
            {
              id: 'event-1',
              user_id: 'user-1',
              mcp_key_id: 'key-1',
              user_email: 'ada@example.com',
              mcp_key_name: 'Laptop agent',
              mcp_key_prefix: 'inx_abc',
              tool_name: 'search_jobs',
              called_at: '2026-07-14T12:00:00Z',
              success: true,
              duration_ms: 20,
              job_id: null,
              result_count: 8,
              error_category: null,
              metadata: { query: 'python' },
            },
          ],
          total: 1,
          page: 1,
          page_size: 50,
          total_pages: 1,
        }}
        filters={{ ...filters, status: 'success' }}
      />
    );

    expect(screen.getByRole('heading', { name: 'MCP usage' })).toBeInTheDocument();
    expect(screen.getByText('97.5%')).toBeInTheDocument();
    expect(screen.getAllByText('search_jobs').length).toBeGreaterThan(0);
    expect(screen.getByLabelText('Result')).toHaveValue('success');
    expect(screen.getByLabelText('Tool')).toBeInTheDocument();
    expect(screen.getByText('SUCCESS')).toBeInTheDocument();
    // Events name the user and key instead of showing raw ids. Detail columns
    // sit behind the row expander at the test viewport's width.
    for (const expander of screen.queryAllByRole('button', { name: 'Show row details' })) {
      fireEvent.click(expander);
    }
    expect(screen.getByRole('link', { name: 'ada@example.com' })).toHaveAttribute(
      'href',
      '/admin/users/user-1'
    );
    expect(screen.getByText('Laptop agent')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Reset' })).toHaveAttribute(
      'href',
      '/admin/agent-usage'
    );
  });

  it('hides the reset link when no filter is applied', () => {
    render(<McpUsageClient stats={stats} tools={[]} daily={[]} events={null} filters={filters} />);
    expect(screen.queryByRole('link', { name: 'Reset' })).toBeNull();
  });

  it('renders independent failure states for partial analytics failures', () => {
    render(
      <McpUsageClient stats={stats} tools={null} daily={null} events={null} filters={filters} />
    );
    expect(screen.getByText('Failed to load tool breakdown.')).toBeInTheDocument();
    expect(screen.getByText('Daily activity could not be loaded.')).toBeInTheDocument();
    expect(screen.getByText('Failed to load recent MCP events.')).toBeInTheDocument();
  });
});
