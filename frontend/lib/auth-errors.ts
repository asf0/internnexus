/**
 * Sign-in failures the backend reports with a stable `detail.code` on
 * POST /auth/oauth/callback, and the only text the UI ever shows for them.
 * Any other backend error text is deliberately never surfaced.
 */
export const SIGN_IN_ERROR_MESSAGES = {
  account_exists_other_provider:
    'An account with this email already exists. Sign in with the provider you used originally.',
  account_deactivated: 'This account has been deactivated.',
} as const;

export type SignInErrorCode = keyof typeof SIGN_IN_ERROR_MESSAGES;

/** The expected HTTP status for each code; a mismatch is treated as an unknown error. */
export const SIGN_IN_ERROR_STATUS: Record<SignInErrorCode, number> = {
  account_exists_other_provider: 409,
  account_deactivated: 403,
};

export function isSignInErrorCode(value: unknown): value is SignInErrorCode {
  return (
    typeof value === 'string' && Object.prototype.hasOwnProperty.call(SIGN_IN_ERROR_MESSAGES, value)
  );
}

/** Query value for `?auth=` on the page the visitor lands on after a refused sign-in. */
export const SIGN_IN_ERROR_AUTH_PARAM = 'error';
/** Query key carrying the SignInErrorCode next to `?auth=error`. */
export const SIGN_IN_ERROR_CODE_PARAM = 'reason';

export function signInErrorRedirectPath(code: SignInErrorCode): string {
  return `/?auth=${SIGN_IN_ERROR_AUTH_PARAM}&${SIGN_IN_ERROR_CODE_PARAM}=${code}`;
}

/** Message for a `?reason=` query value, or null for anything not on the allowlist. */
export function signInErrorMessage(value: string | null | undefined): string | null {
  return isSignInErrorCode(value) ? SIGN_IN_ERROR_MESSAGES[value] : null;
}
