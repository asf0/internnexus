import { beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  auth: vi.fn(),
  getBackendToken: vi.fn(),
  backendFetch: vi.fn(),
  redirect: vi.fn((url: string) => {
    throw new Error(`NEXT_REDIRECT ${url}`);
  }),
}));
vi.mock('@/auth', () => ({ auth: mocks.auth }));
vi.mock('next/navigation', () => ({ redirect: mocks.redirect }));
vi.mock('next/headers', () => ({ headers: async () => new Headers() }));
vi.mock('@/lib/auth.server', () => ({ getBackendToken: mocks.getBackendToken }));
vi.mock('@/components/toolbar', () => ({ Toolbar: () => null }));
vi.mock('@/components/jobs', () => ({ JobList: () => null }));

import HomePage from '@/app/(public)/(home)/page';

const SIGN_IN = '/?auth=required&callbackUrl=%2F%3Fsaved_only%3D1%26search%3Dqa';
const EXPIRED = `/api/auth/expired?next=${encodeURIComponent(SIGN_IN)}`;

const open = (params: Record<string, string>) =>
  HomePage({ searchParams: Promise.resolve(params) });
const savedJobs = () => open({ saved_only: '1', search: 'qa' });

/** Answers `/jobs` with `jobsStatus`, everything else with `otherStatus`. */
function backend(jobsStatus: number, otherStatus = 200) {
  const list = { items: [], total: 0, page: 1, page_size: 20 };
  const home = { unread_count: 0, saved_job_ids: [], applied_job_ids: [] };
  const fetchMock = vi.fn(async (input: string) => {
    const { pathname } = new URL(input);
    if (pathname === '/jobs') return Response.json(list, { status: jobsStatus });
    if (pathname === '/users/me/home-state') return Response.json(home, { status: otherStatus });
    return Response.json([], { status: otherStatus });
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

describe('home page with ?saved_only=1', () => {
  beforeEach(() => {
    mocks.redirect.mockClear();
    mocks.auth.mockResolvedValue({ user: { name: 'Alex' } });
    mocks.getBackendToken.mockResolvedValue({ ok: true, token: 't' });
  });

  it('sends a signed-out visitor to the sign-in prompt and back', async () => {
    mocks.auth.mockResolvedValue(null);
    const fetchMock = backend(401);

    await expect(savedJobs()).rejects.toThrow('NEXT_REDIRECT');
    expect(mocks.redirect).toHaveBeenCalledWith(SIGN_IN);
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('does not redirect the page it sends them to', async () => {
    mocks.auth.mockResolvedValue(null);
    backend(200);

    const target = Object.fromEntries(new URL(SIGN_IN, 'http://x').searchParams);
    await expect(open(target)).resolves.toBeTruthy();
    expect(mocks.redirect).not.toHaveBeenCalled();
  });

  // Whichever request fails first, the visitor ends on the same sign-in prompt.
  it.each([
    ['only /jobs rejects it', 401, 200],
    ['every endpoint rejects it', 401, 401],
    ['only home-state rejects it', 200, 401],
  ])('clears a revoked session when %s', async (_name, jobs, other) => {
    backend(jobs, other);

    await expect(savedJobs()).rejects.toThrow('NEXT_REDIRECT');
    for (const [url] of mocks.redirect.mock.calls) expect(url).toBe(EXPIRED);
  });

  it('clears a session without a usable backend token', async () => {
    mocks.getBackendToken.mockResolvedValue({ ok: false, reason: 'expired' });
    backend(401);

    await expect(savedJobs()).rejects.toThrow('NEXT_REDIRECT');
    for (const [url] of mocks.redirect.mock.calls) expect(url).toBe(EXPIRED);
  });

  it('still shows the error page when the backend is down', async () => {
    backend(503);

    await expect(savedJobs()).rejects.toThrow('Unable to load jobs (503)');
    expect(mocks.redirect).not.toHaveBeenCalled();
  });
});
