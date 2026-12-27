'use client';

import { useState, useEffect } from 'react';
import { fetchClicksByUser } from '@/app/actions/admin';
import type { ClicksByUser } from './types';

export function useClicksByUser(limit = 20) {
  const [clicksByUser, setClicksByUser] = useState<ClicksByUser[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    async function load() {
      setLoading(true);
      setError(null);
      try {
        const result = await fetchClicksByUser(limit);
        if (cancelled) return;
        if (result.error) {
          setError(result.error);
        } else if (result.data) {
          setClicksByUser(result.data);
        }
      } catch {
        if (cancelled) return;
        setError('Failed to load user click data');
      } finally {
        if (!cancelled) setLoading(false);
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [limit]);

  return { clicksByUser, loading, error };
}
