import 'react-native-url-polyfill/auto';
import 'react-native-get-random-values';
import { createClient, processLock } from '@supabase/supabase-js';
import { secureStorage } from './secureStorage';

export const SUPABASE_URL = 'https://boqsucwgrskzaegnalss.supabase.co';
export const SUPABASE_PUBLISHABLE_KEY = 'sb_publishable_MmNrWy9z-H_zE-RJtupxww_TcXXnWT4';

export const supabase = createClient(SUPABASE_URL, SUPABASE_PUBLISHABLE_KEY, {
  auth: {
    storage: secureStorage,
    persistSession: true,
    autoRefreshToken: true,
    detectSessionInUrl: false,
    flowType: 'pkce',
    lock: processLock,
  },
});
