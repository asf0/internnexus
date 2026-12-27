'use client';

import { useCallback, useEffect, useRef, useState } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { useAdminNavigation } from './AdminNavigation';

const DEFAULT_DEBOUNCE_MS = 350;

/**
 * Shared transition navigation + URL query builder for server-rendered admin
 * list pages (`JobsClient`, `UsersClient`). Uses the admin transition when
 * inside the shell, falling back to `useRouter` in isolation/tests.
 */
export function useAdminListNavigation(
  basePath: string,
  defaultValues?: Readonly<Record<string, string>>
) {
  const router = useRouter();
  const searchParams = useSearchParams();
  const navigation = useAdminNavigation();

  const navigate = navigation?.navigate;
  const go = useCallback(
    (href: string, replace = false) => {
      if (navigate) navigate(href, { replace });
      else if (replace) router.replace(href, { scroll: false });
      else router.push(href, { scroll: false });
    },
    [navigate, router]
  );

  const reload = useCallback(
    () => (navigation ? navigation.refresh() : router.refresh()),
    [navigation, router]
  );

  const defaultValuesRef = useRef(defaultValues);
  defaultValuesRef.current = defaultValues;

  const buildUrl = useCallback(
    (changes: Record<string, string | null>) => {
      const params = new URLSearchParams(searchParams.toString());
      const defaults = defaultValuesRef.current;
      for (const [key, value] of Object.entries(changes)) {
        if (value === null || value === '' || (defaults && defaults[key] === value)) {
          params.delete(key);
        } else {
          params.set(key, value);
        }
      }
      if (!Object.prototype.hasOwnProperty.call(changes, 'page')) {
        params.delete('page');
      }
      const query = params.toString();
      return query ? `${basePath}?${query}` : basePath;
    },
    [basePath, searchParams]
  );

  return {
    go,
    reload,
    buildUrl,
    searchParams,
    pending: navigation?.pending ?? false,
  };
}

/**
 * Keeps a local text input in sync with a URL query param while debouncing
 * edits back into the URL. Tracks the last value pushed by this hook so
 * in-flight navigations don't clobber newly typed characters, while external
 * URL changes (Back/Forward, Clear filters) reset the input.
 */
export function useDebouncedUrlText(
  urlValue: string,
  onCommit: (trimmedValue: string) => void,
  delayMs = DEFAULT_DEBOUNCE_MS
): [string, (next: string) => void] {
  const [text, setText] = useState(urlValue);
  const pushed = useRef(urlValue);
  const commitRef = useRef(onCommit);
  commitRef.current = onCommit;

  useEffect(() => {
    if (pushed.current === urlValue) return;
    pushed.current = urlValue;
    setText(urlValue);
  }, [urlValue]);

  useEffect(() => {
    const trimmed = text.trim();
    if (trimmed === urlValue) return;
    const timer = window.setTimeout(() => {
      pushed.current = trimmed;
      commitRef.current(trimmed);
    }, delayMs);
    return () => window.clearTimeout(timer);
  }, [text, urlValue, delayMs]);

  return [text, setText];
}
