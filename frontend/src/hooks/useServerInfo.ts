import { useEffect, useState } from 'react';
import type { MeResponse, ModelName } from '../types';
import { getMe } from '../services/api';

const ALL_MODELS: ModelName[] = ['sonnet', 'opus', 'haiku'];

/**
 * What the server told us about this deployment: who is signed in and which
 * models it offers. Until `/api/me` answers (or if it is an older server
 * without it) every model is assumed available.
 */
export function useServerInfo(): MeResponse {
  const [info, setInfo] = useState<MeResponse>({ email: null, auth_enabled: false, allowed_models: ALL_MODELS });

  useEffect(() => {
    let cancelled = false;
    getMe()
      .then((me) => {
        if (!cancelled && me.allowed_models.length > 0) setInfo(me);
      })
      .catch(() => {
        // keep the defaults; the server will still refuse a disallowed model
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return info;
}
