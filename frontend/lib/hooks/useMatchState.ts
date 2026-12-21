import { useState, useCallback, useEffect } from 'react';
import { LOCAL_STORAGE_KEYS } from '@/lib/constants';
import {
  MATCH_STATE_UPDATED_EVENT,
  clearStoredMatch,
  readStoredMatch,
  storeMatch,
} from '@/lib/match-storage';
import type { MatchResponse } from '@/lib/types/job';

interface MatchState {
  sessionId: string | null;
  matchScores: Map<string, number>;
  isLoading: boolean;
}

export function useMatchState() {
  const [state, setState] = useState<MatchState>({
    sessionId: null,
    matchScores: new Map(),
    isLoading: true,
  });

  const loadFromStorage = useCallback(() => {
    const { sessionId, scores } = readStoredMatch();
    setState({
      sessionId: sessionId || null,
      matchScores: new Map(Object.entries(scores)),
      isLoading: false,
    });
  }, []);

  useEffect(() => {
    loadFromStorage();

    const onStorage = (event: StorageEvent) => {
      if (event.key === LOCAL_STORAGE_KEYS.MATCH_SCORES) {
        loadFromStorage();
      }
    };
    const onLocalUpdate = () => loadFromStorage();

    window.addEventListener('storage', onStorage);
    window.addEventListener(MATCH_STATE_UPDATED_EVENT, onLocalUpdate);
    return () => {
      window.removeEventListener('storage', onStorage);
      window.removeEventListener(MATCH_STATE_UPDATED_EVENT, onLocalUpdate);
    };
  }, [loadFromStorage]);

  const saveMatches = useCallback((response: MatchResponse) => {
    const scoresMap: Record<string, number> = {};
    response.matches.forEach((match) => {
      scoresMap[match.job_id] = match.match_percentage;
    });

    storeMatch(response.session_id, scoresMap);

    setState({
      sessionId: response.session_id,
      matchScores: new Map(Object.entries(scoresMap)),
      isLoading: false,
    });

    return response.session_id;
  }, []);

  const clearMatches = useCallback(() => {
    clearStoredMatch();
    setState({
      sessionId: null,
      matchScores: new Map(),
      isLoading: false,
    });
  }, []);

  const getMatchPercentage = useCallback(
    (jobId: string): number | undefined => {
      return state.matchScores.get(jobId);
    },
    [state.matchScores]
  );

  return {
    ...state,
    saveMatches,
    clearMatches,
    getMatchPercentage,
  };
}
