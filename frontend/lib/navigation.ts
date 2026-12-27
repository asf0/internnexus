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

  // The URL parser strips tabs/newlines, so "/\t/host" would become "//host".
  for (const ch of path) {
    if (ch.charCodeAt(0) < 0x20 || ch === '\x7f') {
      return false;
    }
  }

  try {
    const base = 'https://internnexus.invalid';
    return new URL(path, base).origin === base;
  } catch {
    return false;
  }
}
