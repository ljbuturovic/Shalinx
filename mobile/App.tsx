import { useCallback, useEffect, useRef, useState } from 'react';
import { ActivityIndicator, Alert, AppState, FlatList, Image, KeyboardAvoidingView,
  Linking, Platform, Pressable, ScrollView, StyleSheet, Text, TextInput,
  useColorScheme, View } from 'react-native';
import { SafeAreaProvider, SafeAreaView } from 'react-native-safe-area-context';
import { StatusBar } from 'expo-status-bar';
import Ionicons from '@expo/vector-icons/Ionicons';
import * as AppleAuthentication from 'expo-apple-authentication';
import * as Crypto from 'expo-crypto';
import { requestRecordingPermissionsAsync, setAudioModeAsync, useAudioStream } from 'expo-audio';
import type { Session } from '@supabase/supabase-js';
import { captureAppleProof, signInWithApple, signInWithGoogle, type AppleProof } from './src/auth';
import appConfig from './app.json';
import { artworkUrl } from './src/artwork';
import { clearDeletedAccountLocal, deleteAccount } from './src/accountDeletion';
import { supabase, AUTH_STORAGE_KEY, SUPABASE_URL,
  SUPABASE_PUBLISHABLE_KEY } from './src/client';
import { secureStorage } from './src/secureStorage';
import { deleteHistory, excludeDeleted, fetchHistory, fetchHistoryCount, insertHistory, mergeHistory,
  newHistoryRow, type HistoryRow } from './src/history';
import { clearPendingDeletes, flushPendingDeletes, forgetDelete, pendingDeleteIds,
  rememberDelete } from './src/deletions';
import { isCurrentAccount } from './src/identity';
import { clearPending, flushPending, forgetPending, pendingFor, rememberPending } from './src/pending';
import { acceptPolicy, fetchPolicyStatus, type PolicyStatus } from './src/policy';
import { recognize, type Song } from './src/recognition';
import { pcmToWav, type PcmChunk } from './src/wav';

type Phase = 'idle' | 'recording' | 'recognizing';
const LIMIT = 50;
const RECOGNITION_DISABLED = process.env.EXPO_PUBLIC_SHALINX_DISABLE_RECOGNITION === '1' ||
  (Boolean(process.env.EXPO_PUBLIC_SHALINX_SUPABASE_URL) &&
    process.env.EXPO_PUBLIC_SHALINX_ENABLE_RECOGNITION !== '1');
const accountSessionInvalid = (error: { code?: string; status?: number } | null) =>
  !!error && (error.status === 401 || error.code === 'user_not_found' ||
    error.code === 'session_not_found' || error.code === 'refresh_token_not_found');
const PUBLIC_PAGES = {
  privacy: process.env.EXPO_PUBLIC_SHALINX_PRIVACY_URL || 'https://ljbuturovic.github.io/Shalinx/privacy/',
  terms: process.env.EXPO_PUBLIC_SHALINX_TERMS_URL || 'https://ljbuturovic.github.io/Shalinx/terms/',
  support: process.env.EXPO_PUBLIC_SHALINX_SUPPORT_URL || 'https://ljbuturovic.github.io/Shalinx/',
};
const isHttps = (value: string | null) => {
  if (!value) return false;
  try { return new URL(value).protocol === 'https:'; } catch { return false; }
};

function ArtworkThumbnail({ link }: { link: string | null }) {
  const [failed, setFailed] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const uri = artworkUrl(link);
  return <View style={[styles.artwork, styles.placeholder]}>
    {!loaded && <Text>♫</Text>}
    {uri && !failed && <Image source={{ uri }}
      style={[styles.artwork, styles.artworkImage, !loaded && { opacity: 0 }]}
      onLoad={() => setLoaded(true)} onError={() => { setFailed(true); setLoaded(false); }} />}
  </View>;
}

function AppScreen() {
  const dark = useColorScheme() === 'dark';
  const colors = dark ? { bg: '#111827', panel: '#1f2937', text: '#f9fafb', muted: '#9ca3af' } :
    { bg: '#f7f8fa', panel: '#ffffff', text: '#202b3a', muted: '#64748b' };
  const [session, setSession] = useState<Session | null>(null);
  const [booting, setBooting] = useState(true);
  const [authBusy, setAuthBusy] = useState(false);
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [deletionPending, setDeletionPending] = useState(false);
  const [policyStatus, setPolicyStatus] = useState<PolicyStatus | null>(null);
  const [policyChecks, setPolicyChecks] = useState({ age: false, terms: false, privacy: false });
  const [policyBusy, setPolicyBusy] = useState(false);
  const [emailMode, setEmailMode] = useState(false);
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [rows, setRows] = useState<HistoryRow[]>([]);
  const [historyCount, setHistoryCount] = useState<number | null>(null);
  const [selected, setSelected] = useState<HistoryRow | null>(null);
  const [latest, setLatest] = useState<Song | null>(null);
  const [phase, setPhase] = useState<Phase>('idle');
  const [seconds, setSeconds] = useState(0);
  const [remaining, setRemaining] = useState<number | null>(null);
  const [message, setMessage] = useState('');
  const [syncMessage, setSyncMessage] = useState('');
  const [loadingHistory, setLoadingHistory] = useState(false);
  const [moreAvailable, setMoreAvailable] = useState(false);
  const ownerRef = useRef<string | null>(null);
  const epochRef = useRef(0);
  const attemptRef = useRef(0);
  const busyRef = useRef(false);
  const authBusyRef = useRef(false);
  const captureRef = useRef(false);
  const chunksRef = useRef<PcmChunk[]>([]);
  const cursorRef = useRef<HistoryRow | null>(null);
  const hiddenIdsRef = useRef<Set<string>>(new Set());
  const timeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const tickRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const { stream } = useAudioStream({
    sampleRate: 44100, channels: 1, encoding: 'int16',
    onBuffer: buffer => {
      if (captureRef.current && chunksRef.current.length < 5000) {
        chunksRef.current.push({ data: buffer.data.slice(0), sampleRate: buffer.sampleRate, channels: buffer.channels });
      }
    },
  });

  const stopCapture = useCallback(() => {
    captureRef.current = false;
    if (timeoutRef.current) clearTimeout(timeoutRef.current);
    if (tickRef.current) clearInterval(tickRef.current);
    timeoutRef.current = null;
    tickRef.current = null;
    stream.stop();
    void setAudioModeAsync({ allowsRecording: false }).catch(() => {});
  }, [stream]);

  const purgeDeletedLocal = useCallback(async (userId: string): Promise<boolean> => {
    if (ownerRef.current !== userId) return true;
    epochRef.current++; attemptRef.current++; ownerRef.current = null;
    stopCapture(); chunksRef.current = []; busyRef.current = false;
    setRows([]); setHistoryCount(null); setSelected(null); setLatest(null); setRemaining(null);
    setMoreAvailable(false); setSession(null); setPhase('idle');
    setDeletionPending(false);
    return clearDeletedAccountLocal(userId, {
      clearPending, clearPendingDeletes,
      signOut: async () => { const { error } = await supabase.auth.signOut({ scope: 'local' });
        if (error && error.code !== 'user_not_found') throw error; },
      clearSavedSession: () => secureStorage.removeItem(AUTH_STORAGE_KEY),
    });
  }, [stopCapture]);

  const refreshHistory = useCallback(async (userId: string, append = false) => {
    const epoch = epochRef.current;
    if (ownerRef.current !== userId) return;
    setLoadingHistory(true);
    try {
      const verified = await supabase.auth.getUser();
      if (accountSessionInvalid(verified.error) ||
          (!verified.error && !verified.data.user)) {
        const clean = await purgeDeletedLocal(userId);
        setMessage(clean ? 'Session is no longer valid. Local account history was cleared.' :
          'Session is no longer valid. Some local data could not be cleared; contact support.');
        return;
      }
      if (verified.error || verified.data.user?.id !== userId) throw new Error('Session unavailable.');
      await flushPendingDeletes(supabase, userId,
        () => isCurrentAccount(ownerRef.current, epochRef.current, userId, epoch));
      const cursor = append ? cursorRef.current ?? undefined : undefined;
      const page = await fetchHistory(supabase, userId, cursor, LIMIT);
      if (!isCurrentAccount(ownerRef.current, epochRef.current, userId, epoch)) return;
      cursorRef.current = page[page.length - 1] ?? null;
      const pendingDeletes = await pendingDeleteIds(userId);
      const deleted = new Set([...pendingDeletes, ...hiddenIdsRef.current]);
      if (!isCurrentAccount(ownerRef.current, epochRef.current, userId, epoch)) return;
      const visible = excludeDeleted(page, deleted);
      setRows(previous => append ? mergeHistory(previous, visible, userId) : visible);
      setMoreAvailable(page.length === LIMIT);
      setSyncMessage(pendingDeletes.length ? 'Deletion waiting to sync' : 'History synced');
      if (!append) {
        const saved = await flushPending(supabase, userId,
          () => isCurrentAccount(ownerRef.current, epochRef.current, userId, epoch));
        if (saved && isCurrentAccount(ownerRef.current, epochRef.current, userId, epoch)) {
          const updated = await fetchHistory(supabase, userId, undefined, LIMIT);
          if (isCurrentAccount(ownerRef.current, epochRef.current, userId, epoch)) {
            const hidden = new Set([...await pendingDeleteIds(userId), ...hiddenIdsRef.current]);
            if (!isCurrentAccount(ownerRef.current, epochRef.current, userId, epoch)) return;
            setRows(excludeDeleted(updated, hidden));
            cursorRef.current = updated[updated.length - 1] ?? null;
            setMoreAvailable(updated.length === LIMIT);
          }
        }
        try {
          const pending = await pendingFor(userId);
          const pendingDeletions = await pendingDeleteIds(userId);
          const excluded = new Set([...pendingDeletions, ...hiddenIdsRef.current,
            ...pending.map(row => row.id)]);
          const count = await fetchHistoryCount(supabase, userId, excluded);
          if (isCurrentAccount(ownerRef.current, epochRef.current, userId, epoch))
            setHistoryCount(count + pending.filter(row =>
              !pendingDeletions.includes(row.id) && !hiddenIdsRef.current.has(row.id)).length);
        } catch {
          // Keep the last known count while an offline history refresh is pending.
        }
      }
    } catch {
      if (epoch === epochRef.current) setSyncMessage('History sync unavailable. Pull down to retry.');
    } finally {
      if (epoch === epochRef.current) setLoadingHistory(false);
    }
  }, [purgeDeletedLocal]);

  useEffect(() => {
    const subscription = supabase.auth.onAuthStateChange((_event, nextSession) => {
      const nextOwner = nextSession?.user.id ?? null;
      if (nextOwner !== ownerRef.current) {
        epochRef.current++;
        attemptRef.current++;
        ownerRef.current = nextOwner;
        stopCapture();
        chunksRef.current = [];
        cursorRef.current = null;
        hiddenIdsRef.current = new Set();
        setRows([]); setHistoryCount(null); setSelected(null); setLatest(null); setRemaining(null);
        setMoreAvailable(false); setSyncMessage(''); setPhase('idle'); setDeletionPending(false);
        setPolicyStatus(null); setPolicyChecks({ age: false, terms: false, privacy: false });
      }
      setSession(nextSession);
      setBooting(false);
    }).data.subscription;
    void supabase.auth.getSession().then(({ data }) => {
      if (data.session && ownerRef.current === null) {
        ownerRef.current = data.session.user.id;
        epochRef.current++;
        setSession(data.session);
      }
      setBooting(false);
    }).catch(() => setBooting(false));
    return () => subscription.unsubscribe();
  }, [stopCapture]);

  useEffect(() => {
    const userId = session?.user.id;
    if (!userId) return;
    void fetchPolicyStatus(supabase).then(status => {
      if (ownerRef.current === userId) setPolicyStatus(status);
    }).catch(() => { if (ownerRef.current === userId) setMessage('Policy status unavailable. Check your connection.'); });
    void refreshHistory(userId);
    const interval = setInterval(() => {
      if (AppState.currentState === 'active') void refreshHistory(userId);
    }, 60_000);
    return () => clearInterval(interval);
  }, [session?.user.id]); // Refreshes once per account; foreground refresh is below.

  useEffect(() => {
    if (AppState.currentState === 'active') supabase.auth.startAutoRefresh();
    const subscription = AppState.addEventListener('change', state => {
      if (state === 'active') {
        supabase.auth.startAutoRefresh();
        if (ownerRef.current) void refreshHistory(ownerRef.current);
      } else {
        supabase.auth.stopAutoRefresh();
        if (captureRef.current) {
          attemptRef.current++;
          stopCapture(); chunksRef.current = []; busyRef.current = false;
          setPhase('idle'); setMessage('Recording interrupted. No audio was sent.');
        }
      }
    });
    return () => { subscription.remove(); supabase.auth.stopAutoRefresh(); };
  }, [refreshHistory, stopCapture]);

  const authAction = async (action: () => Promise<void>) => {
    if (authBusyRef.current) return;
    authBusyRef.current = true;
    setAuthBusy(true); setMessage('Signing in…');
    try { await action(); setMessage('Signed in.'); }
    catch (error) { setMessage(error instanceof Error ? error.message : 'Sign-in failed.'); }
    finally { authBusyRef.current = false; setAuthBusy(false); }
  };

  const emailSignIn = async () => {
    if (!email.trim() || !password) { setMessage('Enter your email and password.'); return; }
    await authAction(async () => {
      const { error } = await supabase.auth.signInWithPassword({ email: email.trim(), password });
      if (error) throw new Error('Email sign-in failed. Check your details and connection.');
      setPassword('');
    });
  };

  const signOut = async () => {
    const userId = ownerRef.current;
    if (!userId || busyRef.current) return;
    const pending = await pendingFor(userId);
    const proceed = async () => {
      epochRef.current++;
      ownerRef.current = null;
      setRows([]); setHistoryCount(null); setSelected(null); setLatest(null); setRemaining(null);
      setPolicyStatus(null); setPolicyChecks({ age: false, terms: false, privacy: false });
      setDeletionPending(false);
      await clearPending(userId);
      await supabase.auth.signOut({ scope: 'local' });
      setSession(null); setMessage('Signed out.');
    };
    if (pending.length) {
      Alert.alert('Unsynced history', `${pending.length} recognition(s) have not been saved online. Sign out and discard them?`,
        [{ text: 'Stay signed in', style: 'cancel' }, { text: 'Sign out', style: 'destructive', onPress: () => { void proceed(); } }]);
    } else await proceed();
  };

  const performAccountDeletion = async (method: 'email' | 'google' | 'apple',
                                        emailPassword?: string) => {
    const userId = ownerRef.current;
    if (!userId || busyRef.current || authBusyRef.current) return;
    busyRef.current = true; setDeleteBusy(true);
    setMessage('Verifying your account…');
    try {
      const before = (await supabase.auth.getSession()).data.session;
      if (!before || before.user.id !== userId) throw new Error('Sign in again before deleting your account.');
      let appleProof: AppleProof | null = null;
      if (method === 'email') {
        const address = before.user.email;
        if (!address || !emailPassword) throw new Error('Enter your current password.');
        const { data, error } = await supabase.auth.signInWithPassword({ email: address,
          password: emailPassword });
        if (error || !data.user?.id) throw new Error('Password verification failed.');
        if (data.user.id !== userId) {
          await supabase.auth.setSession({ access_token: before.access_token,
            refresh_token: before.refresh_token });
          throw new Error('That password belongs to another Shalinx account.');
        }
      } else if (method === 'google') await signInWithGoogle(userId);
      else appleProof = await signInWithApple(userId);
      const verified = await supabase.auth.getUser();
      if (verified.error || verified.data.user?.id !== userId)
        throw new Error('Reauthentication did not match this account.');
      if (!appleProof && verified.data.user.identities?.some(identity => identity.provider === 'apple')) {
        // A linked Apple identity may be revoked even when Google/email was used
        // to confirm deletion. If this second prompt is canceled, follow TN3194.
        try { appleProof = await captureAppleProof(); } catch { /* manual fallback */ }
      }
      const current = (await supabase.auth.getSession()).data.session;
      if (!current || current.user.id !== userId) throw new Error('Session unavailable.');
      setMessage('Deleting your account…');
      const result = await deleteAccount(current.access_token, SUPABASE_URL,
        SUPABASE_PUBLISHABLE_KEY, appleProof);
      if (result.code === 'deleted') {
        const clean = await purgeDeletedLocal(userId);
        const appleNote = result.appleRevocation === 'manual_required' ?
          ' Apple access could not be revoked automatically. Remove Shalinx in iPhone Settings → your name → Sign in with Apple.' : '';
        setMessage((clean ? 'Account deleted from Shalinx on all devices.' :
          'Account deleted online; local cleanup needs support.') + appleNote);
      } else if (result.code === 'pending' || result.code === 'unavailable') {
        const check = await supabase.auth.getUser();
        if (accountSessionInvalid(check.error) || (!check.error && !check.data.user)) {
          const clean = await purgeDeletedLocal(userId);
          setMessage(clean ? 'Account deletion confirmed. Local history was cleared.' :
            'Account deletion confirmed; local cleanup needs support.');
        } else {
          setDeletionPending(true);
          setMessage('Deletion could not be confirmed. Recognition is blocked until you sign in again and retry, or contact support.');
        }
      } else if (result.code === 'reauthentication_required') {
        setMessage('Sign in again to confirm deletion, then retry.');
      }
    } catch (error) {
      setMessage(error instanceof Error ? error.message : 'Account deletion failed.');
    } finally { busyRef.current = false; setDeleteBusy(false); }
  };

  const confirmAccountDeletion = () => {
    Alert.alert('Delete Shalinx account?',
      'This permanently removes your account, linked sign-in identities and cloud song history across Linux and iPhone. This is different from deleting one song or signing out. Other devices clear their local copy when they next connect.', [
        { text: 'Cancel', style: 'cancel' },
        { text: 'Continue to verification', style: 'destructive', onPress: () => {
          void (async () => {
            const verified = await supabase.auth.getUser();
            if (verified.error || verified.data.user?.id !== ownerRef.current) {
              setMessage('Sign in again before deleting your account.'); return;
            }
            const linked = new Set((verified.data.user.identities ?? []).map(item => item.provider));
            const options: Parameters<typeof Alert.alert>[2] = [{ text: 'Cancel', style: 'cancel' }];
            if (linked.has('email')) options.push({ text: 'Email password', onPress: () => {
              Alert.prompt('Verify password', 'Enter your current Shalinx password.',
                value => { void performAccountDeletion('email', value); }, 'secure-text');
            } });
            if (linked.has('google')) options.push({ text: 'Google',
              onPress: () => { void performAccountDeletion('google'); } });
            if (linked.has('apple')) options.push({ text: 'Apple',
              onPress: () => { void performAccountDeletion('apple'); } });
            if (options.length === 1) { setMessage('No linked sign-in method is available. Contact support.'); return; }
            Alert.alert('Verify your identity', 'Sign in again with a linked method to delete this account.', options);
          })();
        } },
      ]);
  };

  const openAccount = () => {
    const options: Parameters<typeof Alert.alert>[2] = [
      { text: 'Close', style: 'cancel' },
      { text: 'Delete account', style: 'destructive', onPress: confirmAccountDeletion },
    ];
    for (const [label, url] of [['Privacy Policy', PUBLIC_PAGES.privacy],
      ['Terms of Use', PUBLIC_PAGES.terms], ['Support', PUBLIC_PAGES.support]] as const) {
      if (isHttps(url ?? null)) options.push({ text: label, onPress: () => { void Linking.openURL(url!); } });
    }
    Alert.alert('Account settings', session?.user.email ?? session?.user.id ?? '', options);
  };

  const confirmDelete = (row: HistoryRow) => {
    const userId = ownerRef.current;
    if (!userId || row.user_id !== userId) return;
    Alert.alert('Delete recognition', `Delete “${row.title}” by ${row.artist} from all devices?`, [
      { text: 'Cancel', style: 'cancel' },
      { text: 'Delete', style: 'destructive', onPress: () => {
        void (async () => {
          const epoch = epochRef.current;
          hiddenIdsRef.current.add(row.id);
          try {
            await rememberDelete(userId, row.id);
          } catch {
            if (isCurrentAccount(ownerRef.current, epochRef.current, userId, epoch)) {
              hiddenIdsRef.current.delete(row.id);
              setMessage('Could not save the deletion. Try again.');
            }
            return;
          }
          await forgetPending(userId, row.id).catch(() => {});
          if (!isCurrentAccount(ownerRef.current, epochRef.current, userId, epoch)) return;
          setRows(previous => previous.filter(item => item.id !== row.id));
          setHistoryCount(previous => previous === null ? null : Math.max(0, previous - 1));
          setSelected(null);
          setSyncMessage('Deleting from other devices…');
          try {
            await deleteHistory(supabase, userId, row.id);
            await forgetDelete(userId, row.id);
            if (isCurrentAccount(ownerRef.current, epochRef.current, userId, epoch))
              setSyncMessage('Deleted from shared history');
          } catch {
            if (isCurrentAccount(ownerRef.current, epochRef.current, userId, epoch))
              setSyncMessage('Deletion waiting to sync');
          }
        })();
      } },
    ]);
  };

  const cancelRecording = () => {
    attemptRef.current++;
    stopCapture(); chunksRef.current = []; busyRef.current = false;
    setPhase('idle'); setMessage('Recording canceled. No audio was sent.');
  };

  const finishRecording = async (userId: string | null, epoch: number, attempt: number, testOnly: boolean) => {
    stopCapture();
    if (!isCurrentAccount(ownerRef.current, epochRef.current, userId, epoch) ||
        attempt !== attemptRef.current) { chunksRef.current = []; return; }
    const chunks = chunksRef.current;
    chunksRef.current = [];
    try {
      setPhase('recognizing'); setMessage('Checking recording…');
      const wav = pcmToWav(chunks);
      if (testOnly) {
        setMessage(`Microphone WAV passed local validation: ${wav.byteLength} bytes, ${(wav.byteLength - 44) / 88200} seconds. No audio was sent.`);
        return;
      }
      const auth = await supabase.auth.getUser();
      if (auth.error || auth.data.user?.id !== userId) throw new Error('Session unavailable. Sign in again.');
      let current = (await supabase.auth.getSession()).data.session;
      if (!current) throw new Error('Session unavailable. Sign in again.');
      if (current.expires_at && current.expires_at < Date.now() / 1000 + 60) {
        const refreshed = await supabase.auth.refreshSession();
        if (refreshed.error || !refreshed.data.session) throw new Error('Session expired. Sign in again.');
        current = refreshed.data.session;
      }
      if (!isCurrentAccount(ownerRef.current, epochRef.current, userId, epoch) || attempt !== attemptRef.current) return;
      setMessage('Identifying song…');
      const requestId = Crypto.randomUUID();
      const outcome = await recognize(wav, current.access_token, requestId,
        SUPABASE_URL, SUPABASE_PUBLISHABLE_KEY);
      if (!isCurrentAccount(ownerRef.current, epochRef.current, userId, epoch) || attempt !== attemptRef.current) return;
      if (outcome.remaining !== null) setRemaining(outcome.remaining);
      if (outcome.kind === 'match') {
        const row = newHistoryRow(outcome.song, userId, Crypto.randomUUID());
        setLatest(outcome.song);
        setMessage(`${outcome.song.title} — ${outcome.song.artist}`);
        try {
          await insertHistory(supabase, row);
          if (epoch === epochRef.current && ownerRef.current === userId) void refreshHistory(userId);
        } catch {
          if (epoch === epochRef.current && ownerRef.current === userId) {
            try {
              await rememberPending(row);
              setRows(previous => mergeHistory(previous, [row], userId));
              setHistoryCount(previous => previous === null ? null : previous + 1);
              setSyncMessage('Match saved privately; history upload will retry.');
            } catch {
              setSyncMessage('History could not be saved. Note this match before leaving.');
            }
          }
        }
      } else if (outcome.kind === 'no_match') setMessage('No song recognized. Try a clearer ten-second sample.');
      else {
        setMessage(outcome.message);
        if (outcome.message.startsWith('Confirm age 16+')) {
          void fetchPolicyStatus(supabase).then(status => {
            if (ownerRef.current === userId) setPolicyStatus(status);
          }).catch(() => {});
        }
      }
    } catch (error) {
      if (epoch === epochRef.current) setMessage(error instanceof Error ? error.message : 'Recording failed.');
    } finally {
      if (attempt === attemptRef.current) { busyRef.current = false; setPhase('idle'); }
    }
  };

  const beginRecording = async (testOnly = false) => {
    const userId = ownerRef.current;
    if ((!userId && !testOnly) || busyRef.current || deletionPending) return;
    if (!testOnly && RECOGNITION_DISABLED) {
      setMessage('Recognition is disabled for this staging test.');
      return;
    }
    busyRef.current = true;
    const epoch = epochRef.current;
    const attempt = ++attemptRef.current;
    try {
      if (!testOnly) {
        const status = await fetchPolicyStatus(supabase);
        if (ownerRef.current !== userId || epoch !== epochRef.current) {
          busyRef.current = false; return;
        }
        setPolicyStatus(status);
        if (!status.accepted) {
          busyRef.current = false;
          setMessage('Confirm age 16+, Terms and Privacy Policy before identifying songs.');
          return;
        }
      }
      const permission = await requestRecordingPermissionsAsync();
      if (!permission.granted) throw new Error('Allow microphone access in iPhone Settings to identify nearby music.');
      if (epoch !== epochRef.current || attempt !== attemptRef.current || ownerRef.current !== userId) return;
      chunksRef.current = [];
      captureRef.current = true;
      await stream.start();
      if (attempt !== attemptRef.current) return;
      if (epoch !== epochRef.current || ownerRef.current !== userId) { stopCapture(); return; }
      setSeconds(0); setPhase('recording'); setMessage('Listening to nearby music…');
      tickRef.current = setInterval(() => setSeconds(value => Math.min(value + 1, 10)), 1000);
      timeoutRef.current = setTimeout(() => { void finishRecording(userId, epoch, attempt, testOnly); }, 10_000);
    } catch (error) {
      if (attempt === attemptRef.current) {
        stopCapture(); chunksRef.current = [];
        busyRef.current = false; setPhase('idle');
        setMessage(error instanceof Error ? error.message : 'Could not start recording.');
      }
    }
  };

  const openLink = (link: string | null) => {
    if (isHttps(link)) void Linking.openURL(link!).catch(() => setMessage('Could not open link.'));
  };

  const confirmPolicy = async () => {
    const userId = ownerRef.current;
    const version = policyStatus?.version;
    if (!userId || !version || policyBusy) return;
    setPolicyBusy(true);
    try {
      const status = await acceptPolicy(supabase, userId, version, policyChecks);
      if (ownerRef.current === userId) {
        setPolicyStatus(status);
        setPolicyChecks({ age: false, terms: false, privacy: false });
        setMessage('Age, Terms and Privacy confirmation saved for this account.');
      }
    } catch (error) {
      if (ownerRef.current === userId)
        setMessage(error instanceof Error ? error.message : 'Could not save acceptance.');
    } finally { setPolicyBusy(false); }
  };

  const button = (label: string, onPress: () => void, disabled = false, primary = false) => (
    <Pressable accessibilityRole="button" accessibilityLabel={label} disabled={disabled} onPress={onPress}
      style={[styles.button, primary && styles.primary, disabled && styles.disabled]}>
      <Text style={[styles.buttonText, primary && styles.primaryText]}>{label}</Text>
    </Pressable>
  );

  const displayedHistoryCount = historyCount ?? rows.length;
  const historyLabel = `History (${displayedHistoryCount}${historyCount === null && moreAvailable ? '+' : ''} ${displayedHistoryCount === 1 ? 'song' : 'songs'})`;

  return <SafeAreaView style={[styles.safe, { backgroundColor: colors.bg }]}>
    <StatusBar style={dark ? 'light' : 'dark'} />
    <View style={styles.header}>
      <View style={styles.brand}>
        <Text style={[styles.heading, { color: colors.text }]}>Shalinx</Text>
        <Text style={[styles.version, { color: colors.muted }]}>v{appConfig.expo.version}</Text>
      </View>
      {session && button('Account', openAccount, deleteBusy)}
      {session && button('Sign out', () => { void signOut(); }, phase !== 'idle' || deleteBusy)}
    </View>
    {booting ? <ActivityIndicator accessibilityLabel="Checking session" /> : !session ?
      <KeyboardAvoidingView style={styles.signInFrame} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
      <ScrollView contentContainerStyle={styles.signIn} keyboardShouldPersistTaps="handled"
        keyboardDismissMode="interactive">
        {!emailMode ? <>
        <Text style={[styles.intro, { color: colors.text }]}>Recognize nearby music and share your history with Shalinx on Linux.</Text>
        <Text style={{ color: colors.muted }}>When you tap Identify song, Shalinx sends a roughly ten-second microphone sample through Supabase to AudD. Nearby voices may be captured. No background listening.</Text>
        {isHttps(PUBLIC_PAGES.privacy ?? null) && button('Privacy Policy',
          () => { void Linking.openURL(PUBLIC_PAGES.privacy!); })}
        {isHttps(PUBLIC_PAGES.terms ?? null) && button('Terms of Use',
          () => { void Linking.openURL(PUBLIC_PAGES.terms!); })}
        <Text style={[styles.section, { color: colors.text }]}>Sign in or create an account.</Text>
        <Text style={{ color: colors.muted }}>New accounts are created automatically when you sign in with Apple or Google.</Text>
        {Platform.OS === 'ios' && <AppleAuthentication.AppleAuthenticationButton
          buttonType={AppleAuthentication.AppleAuthenticationButtonType.SIGN_IN}
          buttonStyle={dark ? AppleAuthentication.AppleAuthenticationButtonStyle.WHITE : AppleAuthentication.AppleAuthenticationButtonStyle.BLACK}
          cornerRadius={8} style={styles.apple} onPress={() => { void authAction(async () => {
            await signInWithApple(); }); }} />}
        {button('Sign in with Google', () => { void authAction(signInWithGoogle); }, authBusy, true)}
        {__DEV__ && button(phase === 'recording' ? `Testing microphone ${seconds}/10 s` :
          'Test microphone WAV (no upload)', () => { void beginRecording(true); }, phase !== 'idle')}
        {__DEV__ && phase === 'recording' && button('Cancel recording', cancelRecording)}
        <Text style={[styles.section, { color: colors.text }]}>Sign in with provided credentials.</Text>
        <Text style={{ color: colors.muted }}>For users who have been issued an email and password by the Shalinx administrator.</Text>
        {button('Email / password', () => setEmailMode(true), authBusy)}
        </> : <View>
          <Text style={[styles.section, { color: colors.text }]}>Sign in with provided credentials.</Text>
          <Text style={{ color: colors.muted }}>For users who have been issued an email and password by the Shalinx administrator.</Text>
          <TextInput accessibilityLabel="Email" autoCapitalize="none" keyboardType="email-address"
            autoComplete="email" autoCorrect={false} value={email} onChangeText={setEmail} placeholder="Email"
            placeholderTextColor={colors.muted} style={[styles.input, { color: colors.text, backgroundColor: colors.panel }]} />
          <TextInput accessibilityLabel="Password" secureTextEntry autoComplete="current-password"
            value={password} onChangeText={setPassword} placeholder="Password"
            placeholderTextColor={colors.muted} style={[styles.input, { color: colors.text, backgroundColor: colors.panel }]} />
          {button('Sign in with email', () => { void emailSignIn(); }, authBusy)}
          {button('Other sign-in options', () => setEmailMode(false), authBusy)}
        </View>}
        <Text accessibilityRole="alert" style={[styles.feedback, { color: colors.muted }]}>{message}</Text>
      </ScrollView>
      </KeyboardAvoidingView> : <>
      {button(phase === 'recording' ? `Recording ${seconds}/10 s` :
        phase === 'recognizing' ? 'Identifying…' :
          RECOGNITION_DISABLED ? 'Recognition paused for staging' : 'Identify song',
      () => { void beginRecording(); }, phase !== 'idle' || deleteBusy || deletionPending || RECOGNITION_DISABLED, true)}
      {phase === 'recording' && button('Cancel recording', cancelRecording)}
      {__DEV__ && button('Test microphone WAV (no upload)', () => { void beginRecording(true); }, phase !== 'idle')}
      <Text accessibilityRole="alert" style={[styles.feedback, { color: colors.text }]}>{message || 'Play music near your iPhone, then tap Identify song.'}</Text>
      {latest && <Text style={[styles.latest, { color: colors.text }]} numberOfLines={2}>Latest: {latest.title} — {latest.artist}</Text>}
      <View style={styles.listHeader}><Text style={[styles.section, { color: colors.text }]}>{historyLabel}</Text>
        <Text style={{ color: colors.muted }}>{loadingHistory ? 'Syncing…' : syncMessage}</Text></View>
      <FlatList data={rows} keyExtractor={item => item.id} refreshing={loadingHistory}
        onRefresh={() => { if (ownerRef.current) void refreshHistory(ownerRef.current); }}
        onEndReached={() => { if (moreAvailable && !loadingHistory && ownerRef.current) void refreshHistory(ownerRef.current, true); }}
        onEndReachedThreshold={0.4}
        ListEmptyComponent={<Text style={{ color: colors.muted, padding: 16 }}>No recognitions yet.</Text>}
        renderItem={({ item }) => <View style={[styles.row, { backgroundColor: colors.panel }]}>
          <Pressable accessibilityRole="button" accessibilityLabel={`${item.title} by ${item.artist}`}
            onPress={() => setSelected(item)} style={styles.rowMain}>
          <ArtworkThumbnail key={item.song_link ?? item.id} link={item.song_link} />
          <View style={styles.rowText}><Text style={[styles.title, { color: colors.text }]} numberOfLines={1}>{item.title}</Text>
            <Text style={{ color: colors.muted }} numberOfLines={1}>{item.artist}</Text></View>
          </Pressable>
          <Pressable accessibilityRole="button" accessibilityLabel={`Delete ${item.title}`}
            onPress={() => confirmDelete(item)} hitSlop={8} style={styles.deleteButton}>
            <Ionicons name="trash-outline" size={20} color={colors.muted} />
          </Pressable>
        </View>} />
      <Text style={[styles.footer, { color: colors.muted }]}>{remaining === null ? '' : `Monthly remaining: ${remaining}  ·  `}{syncMessage}</Text>
      {selected && <View style={[styles.details, { backgroundColor: colors.panel }]}>
        <Text style={[styles.title, { color: colors.text }]}>{selected.title} — {selected.artist}</Text>
        <Text style={{ color: colors.muted }}>{selected.album || 'Album unknown'} · {selected.release_date || 'Date unknown'}</Text>
        {button('Open song link', () => openLink(selected.song_link), !isHttps(selected.song_link))}
        {button('Delete recognition', () => confirmDelete(selected))}
        {button('Close details', () => setSelected(null))}
      </View>}
      {policyStatus && !policyStatus.accepted && <View style={[styles.details, styles.policyDetails, { backgroundColor: colors.panel }]}>
        <Text style={[styles.title, { color: colors.text }]}>Before identifying songs</Text>
        {button('Read Terms of Use', () => openLink(PUBLIC_PAGES.terms))}
        {button('Read Privacy Policy', () => openLink(PUBLIC_PAGES.privacy))}
        {([
          ['age', 'I confirm that I am at least 16 years old.'],
          ['terms', 'I have read and accept the Terms of Use.'],
          ['privacy', 'I have read and acknowledge the Privacy Policy.'],
        ] as const).map(([field, label]) => <Pressable key={field} accessibilityRole="checkbox"
          accessibilityState={{ checked: policyChecks[field] }} accessibilityLabel={label}
          onPress={() => setPolicyChecks(previous => ({ ...previous, [field]: !previous[field] }))}
          style={styles.button}><Text style={{ color: colors.text }}>
            {policyChecks[field] ? '☑' : '☐'} {label}</Text></Pressable>)}
        {button(policyBusy ? 'Saving confirmation…' : 'Confirm for this account',
          () => { void confirmPolicy(); }, policyBusy || !Object.values(policyChecks).every(Boolean), true)}
      </View>}
    </>}
  </SafeAreaView>;
}

export default function App() { return <SafeAreaProvider><AppScreen /></SafeAreaProvider>; }

const styles = StyleSheet.create({
  safe: { flex: 1, paddingHorizontal: 14 },
  header: { flexDirection: 'row', alignItems: 'center', gap: 8, paddingVertical: 10 },
  brand: { flex: 1, flexDirection: 'row', alignItems: 'baseline', gap: 5 },
  heading: { fontSize: 27, fontWeight: '700' },
  version: { fontSize: 12 },
  button: { borderRadius: 8, borderWidth: 1, borderColor: '#cbd5e1', paddingVertical: 10, paddingHorizontal: 13, marginBottom: 8, alignItems: 'center' },
  primary: { backgroundColor: '#315fc4', borderColor: '#315fc4', paddingVertical: 15 },
  disabled: { opacity: 0.5 }, buttonText: { color: '#315fc4', fontSize: 15, fontWeight: '600' },
  primaryText: { color: '#ffffff', fontSize: 19 },
  signInFrame: { flex: 1 },
  signIn: { paddingTop: 24, gap: 8 }, intro: { fontSize: 17, lineHeight: 24, marginBottom: 18 },
  apple: { height: 48, width: '100%', marginBottom: 8 },
  input: { borderWidth: 1, borderColor: '#cbd5e1', borderRadius: 8, padding: 12, marginBottom: 8 },
  feedback: { minHeight: 38, paddingVertical: 9, fontSize: 15 },
  latest: { fontSize: 16, fontWeight: '600', paddingBottom: 7 },
  listHeader: { flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center', paddingVertical: 6 },
  section: { fontSize: 18, fontWeight: '600' },
  row: { flexDirection: 'row', alignItems: 'center', minHeight: 56, paddingVertical: 5, paddingHorizontal: 6, marginBottom: 1 },
  rowMain: { flexDirection: 'row', alignItems: 'center', gap: 10, flex: 1 },
  deleteButton: { padding: 8 },
  artwork: { width: 42, height: 42, borderRadius: 4 }, placeholder: { backgroundColor: '#e5eaf2', justifyContent: 'center', alignItems: 'center' },
  artworkImage: { position: 'absolute', left: 0, top: 0 },
  rowText: { flex: 1 }, title: { fontSize: 15, fontWeight: '600' },
  footer: { paddingVertical: 8, fontSize: 12 },
  details: { position: 'absolute', left: 10, right: 10, bottom: 32, borderRadius: 12, padding: 18, borderWidth: 1, borderColor: '#cbd5e1', gap: 7 },
  policyDetails: { zIndex: 2, maxHeight: '90%' },
});
