import { beforeEach, describe, expect, it } from 'vitest';

import { POST } from '@/app/api/internal/job-cache/revalidate/route';

const secret = 'test-job-cache-revalidation-secret';
const jobId = '75079d3a-4ffb-4ffb-9340-8f74cdfe73bf';

describe('job-cache revalidation route', () => {
  beforeEach(() => {
    process.env.JOB_CACHE_REVALIDATION_SECRET = secret;
  });

  it('requires its bearer secret', async () => {
    const response = await POST(
      new Request('http://localhost/api/internal/job-cache/revalidate', { method: 'POST' })
    );
    expect(response.status).toBe(401);
  });

  const post = (body: unknown) =>
    POST(
      new Request('http://localhost/api/internal/job-cache/revalidate', {
        method: 'POST',
        headers: { Authorization: `Bearer ${secret}`, 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      })
    );

  it('rejects ids that are not UUIDs', async () => {
    expect((await post({ job_ids: ['../admin'] })).status).toBe(400);
  });

  it('keeps acknowledging batches for the pipeline and backend', async () => {
    const response = await post({ job_ids: [jobId, jobId] });

    expect(response.status).toBe(200);
    await expect(response.json()).resolves.toEqual({ revalidated: 2 });
  });
});
