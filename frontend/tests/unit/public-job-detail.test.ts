import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { fetchPublicJobDetail } from '@/lib/public-job-detail';

const headers = vi.hoisted(() => vi.fn());
vi.mock('next/headers', () => ({ headers }));

const job = {
  id: '75079d3a-4ffb-4ffb-9340-8f74cdfe73bf',
  source: 'manual',
  title: 'Software Engineering Intern',
  company: 'Example Co',
  location: 'Remote',
  city: null,
  state: null,
  country: 'US',
  apply_url: 'https://example.com/apply',
  job_category: null,
  job_type: 'internship',
  work_mode: 'remote',
  posted_at: null,
  is_active: true,
  description_html: '<p>Safe description</p>',
  description_truncated: false,
};

describe('fetchPublicJobDetail', () => {
  beforeEach(() => {
    headers.mockReset().mockResolvedValue(new Headers());
  });
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
  });

  const ok = () => new Response(JSON.stringify(job), { status: 200 });

  it('never stores the response in the Next data cache', async () => {
    const fetchMock = vi.fn().mockResolvedValue(ok());
    vi.stubGlobal('fetch', fetchMock);

    await expect(fetchPublicJobDetail(job.id)).resolves.toEqual(job);
    expect(fetchMock.mock.calls[0][0]).toBe(`http://localhost:8000/jobs/${job.id}`);
    expect(fetchMock.mock.calls[0][1]).toMatchObject({ cache: 'no-store' });
    expect(fetchMock.mock.calls[0][1]).not.toHaveProperty('next');
  });

  it.each([404, 410, 422])('reports a job the backend answers %s for as gone', async (status) => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status }));
    vi.stubGlobal('fetch', fetchMock);

    await expect(fetchPublicJobDetail(job.id)).resolves.toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it.each([
    ['a 5xx', () => Promise.resolve(new Response(null, { status: 503 }))],
    ['a refused connection', () => Promise.reject(new TypeError('fetch failed'))],
  ])('retries once after %s', async (_name, fail) => {
    const fetchMock = vi.fn().mockImplementationOnce(fail).mockResolvedValueOnce(ok());
    vi.stubGlobal('fetch', fetchMock);

    await expect(fetchPublicJobDetail(job.id)).resolves.toEqual(job);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it('outlasts a backend restart of about two seconds', async () => {
    vi.useFakeTimers();
    const upAt = Date.now() + 2000;
    const fetchMock = vi.fn(async () => {
      if (Date.now() < upAt) throw new TypeError('fetch failed');
      return ok();
    });
    vi.stubGlobal('fetch', fetchMock);

    const result = fetchPublicJobDetail(job.id);
    await vi.runAllTimersAsync();
    await expect(result).resolves.toEqual(job);
  });

  it('gives up after a bounded number of retries', async () => {
    vi.useFakeTimers();
    const started = Date.now();
    const fetchMock = vi.fn().mockRejectedValue(new TypeError('fetch failed'));
    vi.stubGlobal('fetch', fetchMock);

    const result = expect(fetchPublicJobDetail(job.id)).rejects.toThrow('fetch failed');
    await vi.runAllTimersAsync();
    await result;
    expect(fetchMock).toHaveBeenCalledTimes(4);
    expect(Date.now() - started).toBeLessThanOrEqual(3000);
  });

  // A live job must never render as a 404 because of a rate limit.
  it('retries a rate-limited request as the visitor, and never reports it as gone', async () => {
    headers.mockResolvedValue(new Headers({ 'cf-connecting-ip': '198.51.100.9' }));
    const limited = () => new Response(null, { status: 429 });
    const fetchMock = vi.fn().mockResolvedValueOnce(limited()).mockResolvedValueOnce(ok());
    vi.stubGlobal('fetch', fetchMock);

    await expect(fetchPublicJobDetail(job.id)).resolves.toEqual(job);
    expect(fetchMock.mock.calls[0][1]).not.toHaveProperty('headers');
    expect(fetchMock.mock.calls[1][1]).toMatchObject({
      headers: { 'CF-Connecting-IP': '198.51.100.9' },
    });

    fetchMock.mockReset().mockImplementation(async () => limited());
    await expect(fetchPublicJobDetail(job.id)).rejects.toThrow('429');
  });

  it('rejects non-UUID ids without calling the backend', async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);

    await expect(fetchPublicJobDetail('../admin/jobs')).resolves.toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
