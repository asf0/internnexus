import { beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({ requestBackend: vi.fn(), forwardHeaders: vi.fn() }));

vi.mock('@/lib/api.server', () => ({
  requestBackend: mocks.requestBackend,
  getClientForwardHeaders: mocks.forwardHeaders,
  BackendError: class BackendError extends Error {
    constructor(
      public status: number,
      message: string
    ) {
      super(message);
    }
  },
}));

import { fetchJobPage, trackJobClick } from '@/app/actions/jobs';

describe('fetchJobPage', () => {
  beforeEach(() => mocks.requestBackend.mockReset());

  it('uses optional auth for public load-more pages', async () => {
    const data = { items: [], total: 0, page: 2, page_size: 20 };
    mocks.requestBackend.mockResolvedValue({ data });

    await expect(fetchJobPage({ page: 2 })).resolves.toEqual({ ok: true, data });
    expect(mocks.requestBackend).toHaveBeenCalledWith(
      expect.stringContaining('/jobs?'),
      { cache: 'no-store' },
      expect.anything(),
      { auth: 'optional' }
    );
  });

  it('requires auth for saved jobs and surfaces an expired session', async () => {
    mocks.requestBackend.mockResolvedValue({
      failure: { status: 401, message: 'Not authenticated' },
    });

    await expect(fetchJobPage({ page: 2, saved_only: '1' })).resolves.toEqual({
      ok: false,
      error: 'Session expired. Please sign in again.',
    });
    expect(mocks.requestBackend).toHaveBeenCalledWith(
      expect.any(String),
      expect.anything(),
      expect.anything(),
      { auth: 'required' }
    );
  });
});

describe('trackJobClick', () => {
  beforeEach(() => mocks.requestBackend.mockReset());

  it('rejects non-UUID ids before building a backend path', async () => {
    await expect(trackJobClick('../../admin/users')).resolves.toEqual({ error: 'Job not found' });
    expect(mocks.requestBackend).not.toHaveBeenCalled();
  });

  it('forwards the visitor headers to the click endpoint', async () => {
    mocks.forwardHeaders.mockResolvedValue({ 'CF-Connecting-IP': '198.51.100.9' });
    mocks.requestBackend.mockResolvedValue({
      data: { apply_url: 'https://example.com/a', job_id: '75079d3a-4ffb-4ffb-9340-8f74cdfe73bf' },
    });
    await trackJobClick('75079d3a-4ffb-4ffb-9340-8f74cdfe73bf');
    expect(mocks.requestBackend).toHaveBeenCalledWith(
      '/jobs/75079d3a-4ffb-4ffb-9340-8f74cdfe73bf/click',
      expect.objectContaining({
        headers: expect.objectContaining({ 'CF-Connecting-IP': '198.51.100.9' }),
      }),
      undefined,
      { auth: 'optional' }
    );
  });
});
