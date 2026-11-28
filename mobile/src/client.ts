import 'react-native-url-polyfill/auto';
import 'react-native-get-random-values';
import { createClient, processLock } from '@supabase/supabase-js';
import { secureStorage } from './secureStorage';

const overrideUrl = process.env.EXPO_PUBLIC_SHALINX_SUPABASE_URL;
const overrideKey = process.env.EXPO_PUBLIC_SHALINX_SUPABASE_PUBLISHABLE_KEY;
if (Boolean(overrideUrl) !== Boolean(overrideKey))
  throw new Error('Set both staging Supabase overrides, or neither.');

export const SUPABASE_URL = overrideUrl || 'https://boqsucwgrskzaegnalss.supabase.co';
export const SUPABASE_PUBLISHABLE_KEY = overrideKey || 'sb_publishable_MmNrWy9z-H_zE-RJtupxww_TcXXnWT4';
export const AUTH_STORAGE_KEY = `sb-${new URL(SUPABASE_URL).hostname.split('.')[0]}-auth-token`;

export const supabase = createClient(SUPABASE_URL, SUPABASE_PUBLISHABLE_KEY, {
  auth: {
    storage: secureStorage,
    storageKey: AUTH_STORAGE_KEY,
    persistSession: true,
    autoRefreshToken: true,
    detectSessionInUrl: false,
    flowType: 'pkce',
    lock: processLock,
  },
});
