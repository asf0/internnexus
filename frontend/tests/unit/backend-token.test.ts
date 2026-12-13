import { describe, expect, it } from 'vitest';
import { encode } from 'next-auth/jwt';
import { readBackendToken } from '@/lib/backend-token';

const SECRET = 'test-auth-secret-that-is-at-least-32-chars';
const NAME = 'authjs.session-token';

async function sessionCookie(backendToken: string): Promise<string> {
  return encode({ token: { sub: 'u1', backendToken }, secret: SECRET, salt: NAME });
}

const getter = (cookies: Record<string, string>) => (name: string) => cookies[name];

describe('readBackendToken', () => {
  it('reads a whole session cookie', async () => {
    const value = await sessionCookie('backend-jwt');
    await expect(readBackendToken(getter({ [NAME]: value }), SECRET)).resolves.toEqual({
      ok: true,
      token: 'backend-jwt',
    });
  });

  it('reassembles a chunked session cookie in order', async () => {
    const value = await sessionCookie('x'.repeat(4000));
    const third = Math.ceil(value.length / 3);
    const cookies = {
      [`${NAME}.0`]: value.slice(0, third),
      [`${NAME}.1`]: value.slice(third, 2 * third),
      [`${NAME}.2`]: value.slice(2 * third),
    };
    await expect(readBackendToken(getter(cookies), SECRET)).resolves.toEqual({
      ok: true,
      token: 'x'.repeat(4000),
    });
  });

  it('reports a missing cookie', async () => {
    await expect(readBackendToken(getter({}), SECRET)).resolves.toEqual({
      ok: false,
      reason: 'missing',
    });
  });

  it('reports chunks that do not decode as invalid', async () => {
    const cookies = { [`${NAME}.0`]: 'not-a', [`${NAME}.1`]: '-jwe' };
    await expect(readBackendToken(getter(cookies), SECRET)).resolves.toEqual({
      ok: false,
      reason: 'invalid',
    });
  });

  it('prefers a whole cookie over chunks under the same name', async () => {
    const cookies = {
      [NAME]: await sessionCookie('whole'),
      [`${NAME}.0`]: 'stale',
      [`${NAME}.1`]: 'chunks',
    };
    await expect(readBackendToken(getter(cookies), SECRET)).resolves.toEqual({
      ok: true,
      token: 'whole',
    });
  });

  it('treats a gap in the chunk numbering as invalid', async () => {
    const value = await sessionCookie('y'.repeat(3000));
    const half = Math.ceil(value.length / 2);
    const cookies = { [`${NAME}.0`]: value.slice(0, half), [`${NAME}.2`]: value.slice(half) };
    await expect(readBackendToken(getter(cookies), SECRET)).resolves.toEqual({
      ok: false,
      reason: 'invalid',
    });
  });

  it('stops reading chunks at the cap', async () => {
    const reads: string[] = [];
    const getCookie = (name: string) => {
      reads.push(name);
      return name.startsWith(`${NAME}.`) ? 'a' : undefined;
    };
    await readBackendToken(getCookie, SECRET);
    expect(reads.filter((n) => n.startsWith(`${NAME}.`))).toHaveLength(32);
  });

  it('falls through stale cookies under another name to a valid session', async () => {
    const cookies = {
      '__Secure-authjs.session-token.0': 'stale',
      '__Secure-authjs.session-token.1': 'junk',
      [NAME]: await sessionCookie('valid'),
    };
    await expect(readBackendToken(getter(cookies), SECRET)).resolves.toEqual({
      ok: true,
      token: 'valid',
    });
  });
});
