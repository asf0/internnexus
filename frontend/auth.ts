import NextAuth from 'next-auth';
import GitHub from 'next-auth/providers/github';
import Google from 'next-auth/providers/google';
import type { DefaultSession } from 'next-auth';
import { SESSION_MAX_AGE_SECONDS, SESSION_UPDATE_AGE_SECONDS } from '@/lib/constants';
import { BACKEND_URL as backendBaseUrl } from '@/lib/config';
import { getClientForwardHeaders } from '@/lib/client-forward-headers';
import {
  SIGN_IN_ERROR_STATUS,
  isSignInErrorCode,
  signInErrorRedirectPath,
  type SignInErrorCode,
} from '@/lib/auth-errors';

// Fail fast at runtime when the session secret is missing; without this
// NextAuth only errors on the first sign-in attempt. `next build` runs
// without secrets by design, so the build phase is exempt.
const authSecret = process.env.AUTH_SECRET;
if (!authSecret && process.env.NEXT_PHASE !== 'phase-production-build') {
  throw new Error('AUTH_SECRET environment variable is required');
}

export type OAuthProviderName = 'github' | 'google';

type AuthToken = {
  backendToken?: string;
  /** Expiry (epoch seconds) of backendToken, decoded from its payload. */
  backendTokenExp?: number;
  id?: string;
  name?: string | null;
  picture?: string | null;
};

const MAX_NAME_LENGTH = 100;

type OAuthAccount = {
  access_token?: string | null;
  provider: string;
};

export function getEnabledOAuthProviderNames(
  env: Record<string, string | undefined> = process.env
): OAuthProviderName[] {
  const providers = [
    ['github', env.GH_CLIENT_ID, env.GH_CLIENT_SECRET],
    ['google', env.GOOGLE_CLIENT_ID, env.GOOGLE_CLIENT_SECRET],
  ] as const;

  return providers.flatMap(([name, clientId, clientSecret]) => {
    if (Boolean(clientId) !== Boolean(clientSecret)) {
      throw new Error(`${name} OAuth requires both a client ID and client secret`);
    }
    return clientId && clientSecret ? [name] : [];
  });
}

const enabledOAuthProviders = getEnabledOAuthProviderNames();

/**
 * Applies a client-initiated session update. The client is untrusted, so only a
 * trimmed, length-capped display name is accepted; the avatar is never taken
 * from the client.
 */
export function updateSessionToken(token: AuthToken, session: unknown) {
  if (!session || typeof session !== 'object') return;
  if (!('name' in session)) return;
  const name = (session as { name?: unknown }).name;
  if (name === null) {
    token.name = null; // user cleared their name in settings
    return;
  }
  if (typeof name !== 'string') return;
  const trimmed = name.trim().slice(0, MAX_NAME_LENGTH);
  token.name = trimmed || null;
}

/** Reads the `exp` claim (epoch seconds) from a JWT payload without verifying it. */
export function decodeJwtExp(jwt: string | undefined): number | undefined {
  if (!jwt) return undefined;
  const payload = jwt.split('.')[1];
  if (!payload) return undefined;
  try {
    const base64 = payload.replaceAll('-', '+').replaceAll('_', '/');
    const exp = JSON.parse(atob(base64)).exp;
    return typeof exp === 'number' && Number.isFinite(exp) ? exp : undefined;
  } catch {
    return undefined;
  }
}

export function isBackendTokenExpired(
  token: { backendTokenExp?: number },
  nowSeconds = Date.now() / 1000
): boolean {
  return typeof token.backendTokenExp === 'number' && token.backendTokenExp <= nowSeconds;
}

/**
 * The visitor's IP for the sign-in calls below. The backend rate-limits
 * /auth/oauth/callback per client IP; without it every
 * sign-in on the site shares this container's one bucket, so a handful of
 * attempts anywhere locks everyone out and the brute-force limit never
 * applies per attacker. Sign-in runs inside the NextAuth route handler or a
 * server action, where headers() is available; if it ever is not, the call
 * goes out unattributed rather than failing the sign-in.
 */
async function visitorHeaders(): Promise<Record<string, string>> {
  try {
    return await getClientForwardHeaders();
  } catch {
    return {};
  }
}

/** The backend refused the sign-in for a reason the visitor should be told about. */
class SignInRefusedError extends Error {
  constructor(readonly code: SignInErrorCode) {
    super(`Sign-in refused: ${code}`);
  }
}

/**
 * The refusal code in a failed exchange, if the backend sent one we know. Only
 * `detail.code` from an allowlist is read; no other backend text is used.
 */
async function readSignInRefusal(response: Response): Promise<SignInErrorCode | undefined> {
  try {
    const code = (await response.json())?.detail?.code;
    if (isSignInErrorCode(code) && SIGN_IN_ERROR_STATUS[code] === response.status) return code;
  } catch {
    // Not JSON (or an older backend): fall through to the generic failure.
  }
  return undefined;
}

async function exchangeOAuthToken(
  account: OAuthAccount
): Promise<{ accessToken: string; userId: string }> {
  if (!account.access_token) {
    throw new Error('Access token is missing from OAuth provider');
  }

  const response = await fetch(`${backendBaseUrl}/auth/oauth/callback`, {
    method: 'POST',
    headers: { ...(await visitorHeaders()), 'Content-Type': 'application/json' },
    body: JSON.stringify({ provider: account.provider, access_token: account.access_token }),
  });

  if (!response.ok) {
    const refusal = await readSignInRefusal(response.clone());
    if (refusal) throw new SignInRefusedError(refusal);
    if (process.env.NODE_ENV !== 'production') {
      console.error('OAuth callback failed:', await response.text());
    }
    throw new Error('Failed to exchange OAuth token');
  }

  const data = await response.json();
  return { accessToken: data.access_token, userId: data.user.id };
}

type Exchange = Promise<{ accessToken: string; userId: string }>;

// Auth.js passes the same `account` object to the signIn and jwt callbacks, so
// the exchange done in signIn (to be able to refuse the sign-in with a
// message) is reused by jwt instead of calling the backend twice.
const exchanges = new WeakMap<object, Exchange>();

function exchangeOnce(account: OAuthAccount): Exchange {
  let exchange = exchanges.get(account);
  if (!exchange) {
    exchange = exchangeOAuthToken(account);
    exchanges.set(account, exchange);
  }
  return exchange;
}

async function attachOAuthToken(token: AuthToken, account: OAuthAccount): Promise<void> {
  try {
    const { accessToken, userId } = await exchangeOnce(account);
    token.backendToken = accessToken;
    token.id = userId;
  } catch (error) {
    if (process.env.NODE_ENV !== 'production') {
      console.error('OAuth exchange error:', error);
    }
    throw new Error('Unable to establish backend session', { cause: error });
  }
}

// Extend the session type with the backend identity kept in the encrypted Auth.js JWT.
declare module 'next-auth' {
  interface Session {
    user: {
      id?: string;
    } & DefaultSession['user'];
  }

  interface JWT {
    backendToken?: string; // Our backend JWT token
    backendTokenExp?: number;
    id?: string;
  }
}

export const { handlers, signIn, signOut, auth } = NextAuth({
  trustHost: true,
  providers: [
    ...(enabledOAuthProviders.includes('github')
      ? [
          GitHub({
            clientId: process.env.GH_CLIENT_ID!,
            clientSecret: process.env.GH_CLIENT_SECRET!,
          }),
        ]
      : []),
    ...(enabledOAuthProviders.includes('google')
      ? [
          Google({
            clientId: process.env.GOOGLE_CLIENT_ID!,
            clientSecret: process.env.GOOGLE_CLIENT_SECRET!,
          }),
        ]
      : []),
  ],
  callbacks: {
    /**
     * Exchanges the provider token with the backend up front so a refusal the
     * backend explains (account exists under another provider, account
     * deactivated) sends the visitor back to the site with a clear message
     * instead of Auth.js's generic error page. Any other failure is left for
     * the jwt callback, which re-reads the same attempt and fails as before.
     */
    async signIn({ account }) {
      if (account && (account.type === 'oauth' || account.type === 'oidc')) {
        try {
          await exchangeOnce(account);
        } catch (error) {
          if (error instanceof SignInRefusedError) return signInErrorRedirectPath(error.code);
        }
      }
      return true;
    },
    async jwt({ token, account, trigger, session }) {
      // Handle session update (after profile save)
      if (trigger === 'update' && session) {
        updateSessionToken(token, session);
      }

      // Handle OAuth sign-in: exchange the provider token for a backend JWT.
      if (account && (account.type === 'oauth' || account.type === 'oidc')) {
        await attachOAuthToken(token, account);
      }

      // Also covers sessions issued before the expiry was recorded.
      const authToken = token as AuthToken;
      if (authToken.backendToken && (account || !authToken.backendTokenExp)) {
        authToken.backendTokenExp = decodeJwtExp(authToken.backendToken);
      }

      // The backend JWT (24h) can expire while the rolling Auth.js session is
      // still valid; every backend call would then 401 while the user still
      // looks signed in. Returning null makes Auth.js clear the session cookie.
      if (isBackendTokenExpired(authToken)) {
        return null;
      }

      return token;
    },
    async session({ session, token }) {
      // Only expose user ID - backendToken stays in server-side JWT only
      session.user.id = token.id as string;
      session.user.name = (token.name as string) ?? null;
      session.user.email = (token.email as string) ?? null;
      session.user.image = (token.picture as string) ?? null;
      return session;
    },
  },

  session: {
    strategy: 'jwt',
    maxAge: SESSION_MAX_AGE_SECONDS,
    updateAge: SESSION_UPDATE_AGE_SECONDS,
  },
  secret: authSecret,
});
