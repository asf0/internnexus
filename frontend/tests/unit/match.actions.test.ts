import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

// requestBackend forwards the visitor's headers; these tests run outside a request.
vi.mock('next/headers', () => ({ headers: vi.fn(async () => new Headers()) }));
vi.mock('@/lib/auth.server', () => ({
  getBackendToken: vi.fn(),
}));

import { headers } from 'next/headers';
import { getBackendToken } from '@/lib/auth.server';
import {
  matchResume,
  matchProfileResume,
  fetchMatchPage,
  fetchMatchFacets,
} from '@/app/actions/match';

const mockedGetBackendToken = vi.mocked(getBackendToken);
const SESSION_ID = '75079d3a-4ffb-4ffb-9340-8f74cdfe73bf';

const validMatchResponse = {
  matches: [],
  total: 0,
  session_id: 'session-1',
  page: 1,
  page_size: 20,
  total_pages: 0,
};

function stubFetch(response: Response): void {
  vi.stubGlobal(
    'fetch',
    vi.fn(() => Promise.resolve(response))
  );
}

function createFormData(fileName = 'resume.pdf'): FormData {
  const formData = new FormData();
  formData.append('resume', new File(['content'], fileName, { type: 'application/pdf' }));
  return formData;
}

describe('match actions', () => {
  beforeEach(() => {
    mockedGetBackendToken.mockReset();
    stubFetch(
      new Response(JSON.stringify(validMatchResponse), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      })
    );
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  describe('matchResume', () => {
    it('returns session expired error when no backend token is available', async () => {
      mockedGetBackendToken.mockResolvedValue({ ok: false, reason: 'missing' });

      const result = await matchResume(createFormData());

      expect(result.error).toBe('Your session has expired. Please sign in again.');
      expect(fetch).not.toHaveBeenCalled();
    });

    it('sends an Authorization header with the FormData body', async () => {
      mockedGetBackendToken.mockResolvedValue({ ok: true, token: 'token123' });

      await matchResume(createFormData());

      expect(fetch).toHaveBeenCalledWith(
        expect.stringContaining('/match'),
        expect.objectContaining({
          method: 'POST',
          headers: { Authorization: 'Bearer token123' },
          body: expect.any(FormData),
        })
      );
    });

    it('returns session expired error on 401 response', async () => {
      mockedGetBackendToken.mockResolvedValue({ ok: true, token: 'token123' });
      stubFetch(
        new Response(JSON.stringify({ detail: 'Authentication required' }), { status: 401 })
      );

      const result = await matchResume(createFormData());

      expect(result.error).toBe('Your session has expired. Please sign in again.');
    });

    it('returns parsed match response on success', async () => {
      mockedGetBackendToken.mockResolvedValue({ ok: true, token: 'token123' });

      const result = await matchResume(createFormData());

      expect(result).toEqual(expect.objectContaining(validMatchResponse));
    });

    it('falls back to raw text on non-JSON error bodies without double-reading response', async () => {
      mockedGetBackendToken.mockResolvedValue({ ok: true, token: 'token123' });
      stubFetch(
        new Response('<html>502 Bad Gateway</html>', {
          status: 502,
          headers: { 'Content-Type': 'text/html' },
        })
      );

      const result = await matchResume(createFormData());

      expect(result.error).toBe('<html>502 Bad Gateway</html>');
    });

    it('accepts match items whose score_breakdown is null', async () => {
      mockedGetBackendToken.mockResolvedValue({ ok: true, token: 'token123' });
      stubFetch(
        new Response(
          JSON.stringify({
            ...validMatchResponse,
            total: 1,
            total_pages: 1,
            matches: [
              {
                job_id: SESSION_ID,
                score: 0.88,
                match_percentage: 88,
                title: 'Software Intern',
                company: 'Acme',
                location: 'Remote',
                apply_url: 'https://example.com/apply',
                score_breakdown: null,
              },
            ],
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        )
      );

      const result = await matchResume(createFormData());

      expect(result.error).toBeUndefined();
      expect(result.matches).toHaveLength(1);
      expect(result.matches[0]?.score_breakdown).toBeNull();
    });
  });

  describe('matchProfileResume', () => {
    it('returns session expired error when no backend token is available', async () => {
      mockedGetBackendToken.mockResolvedValue({ ok: false, reason: 'missing' });

      const result = await matchProfileResume();

      expect(result.error).toBe('Your session has expired. Please sign in again.');
      expect(fetch).not.toHaveBeenCalled();
    });

    it('sends an Authorization header', async () => {
      mockedGetBackendToken.mockResolvedValue({ ok: true, token: 'token123' });

      await matchProfileResume();

      expect(fetch).toHaveBeenCalledWith(
        expect.stringContaining('/match/profile'),
        expect.objectContaining({
          method: 'POST',
          headers: { Authorization: 'Bearer token123' },
        })
      );
    });

    it('returns session expired error on 401 response', async () => {
      mockedGetBackendToken.mockResolvedValue({ ok: true, token: 'token123' });
      stubFetch(
        new Response(JSON.stringify({ detail: 'Authentication required' }), { status: 401 })
      );

      const result = await matchProfileResume();

      expect(result.error).toBe('Your session has expired. Please sign in again.');
    });

    it('returns parsed match response on success', async () => {
      mockedGetBackendToken.mockResolvedValue({ ok: true, token: 'token123' });

      const result = await matchProfileResume();

      expect(result).toEqual(expect.objectContaining(validMatchResponse));
    });
  });

  describe('error codes', () => {
    it('tags missing-token and 401 results as unauthorized', async () => {
      mockedGetBackendToken.mockResolvedValue({ ok: false, reason: 'missing' });
      expect((await matchProfileResume()).code).toBe('unauthorized');
      expect((await matchResume(createFormData())).code).toBe('unauthorized');

      mockedGetBackendToken.mockResolvedValue({ ok: true, token: 'token123' });
      stubFetch(new Response(JSON.stringify({ detail: 'nope' }), { status: 401 }));
      expect((await matchProfileResume()).code).toBe('unauthorized');
      stubFetch(new Response(JSON.stringify({ detail: 'nope' }), { status: 401 }));
      expect((await matchResume(createFormData())).code).toBe('unauthorized');
    });

    it('distinguishes 401 from an expired match session on page fetches', async () => {
      mockedGetBackendToken.mockResolvedValue({ ok: true, token: 'token123' });
      stubFetch(new Response(JSON.stringify({ detail: 'nope' }), { status: 401 }));
      expect((await fetchMatchPage(SESSION_ID)).code).toBe('unauthorized');

      stubFetch(new Response(JSON.stringify({ detail: 'gone' }), { status: 404 }));
      expect((await fetchMatchPage(SESSION_ID)).code).toBe('match_expired');

      stubFetch(new Response(JSON.stringify({ detail: 'boom' }), { status: 500 }));
      expect((await fetchMatchPage(SESSION_ID)).code).toBeUndefined();
    });

    it('rejects a non-UUID session id before building a backend path', async () => {
      mockedGetBackendToken.mockResolvedValue({ ok: true, token: 'token123' });
      stubFetch(new Response('{}', { status: 200 }));
      for (const id of ['a/b?c', '..', '../../users/me']) {
        expect((await fetchMatchPage(id)).code).toBe('match_expired');
      }
      expect(vi.mocked(fetch)).not.toHaveBeenCalled();
    });

    it('forwards saved_only to the page and facets endpoints', async () => {
      mockedGetBackendToken.mockResolvedValue({ ok: true, token: 'token123' });
      stubFetch(new Response('{}', { status: 200 }));
      await fetchMatchPage(SESSION_ID, 2, 20, { saved_only: 'true' });
      await fetchMatchFacets(SESSION_ID, { saved_only: 'true' });
      const urls = vi.mocked(fetch).mock.calls.map((call) => String(call[0]));
      expect(urls[0]).toContain('saved_only=true');
      expect(urls[1]).toContain(`/match/${SESSION_ID}/facets?saved_only=true`);
    });

    it('puts a UUID session id in the backend path', async () => {
      mockedGetBackendToken.mockResolvedValue({ ok: true, token: 'token123' });
      await fetchMatchPage(SESSION_ID);
      expect(vi.mocked(fetch).mock.calls[0]![0]).toContain(`/match/${SESSION_ID}?`);
    });
  });

  // POST /match and /match/profile are rate-limited per client IP; without
  // the visitor's IP every upload on the site shares one bucket.
  describe('visitor attribution', () => {
    beforeEach(() => {
      mockedGetBackendToken.mockResolvedValue({ ok: true, token: 'tok' });
      vi.mocked(headers).mockResolvedValueOnce(
        new Headers({ 'cf-connecting-ip': '198.51.100.9' }) as never
      );
    });

    it('sends the visitor IP with a resume upload', async () => {
      await matchResume(createFormData());

      expect(vi.mocked(fetch).mock.calls[0]![1]!.headers).toEqual({
        'CF-Connecting-IP': '198.51.100.9',
        Authorization: 'Bearer tok',
      });
    });

    it('sends the visitor IP with a profile match', async () => {
      await matchProfileResume();

      expect(vi.mocked(fetch).mock.calls[0]![1]!.headers).toEqual({
        'CF-Connecting-IP': '198.51.100.9',
        Authorization: 'Bearer tok',
      });
    });
  });
});
