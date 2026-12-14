export function isSafeInternalPath(path: unknown): path is string {
  if (
    typeof path !== 'string' ||
    !path ||
    !path.startsWith('/') ||
    path.startsWith('//') ||
    path.includes('\\')
  ) {
    return false;
  }

  try {
    const base = 'https://internnexus.invalid';
    return new URL(path, base).origin === base;
  } catch {
    return false;
  }
}
