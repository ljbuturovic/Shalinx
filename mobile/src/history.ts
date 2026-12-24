import type { SupabaseClient } from '@supabase/supabase-js';
import type { Song } from './recognition';

export type HistoryRow = {
  id: string;
  user_id: string;
  recognized_at: string;
  title: string;
  artist: string;
  album: string | null;
  release_date: string | null;
  song_link: string | null;
  metadata: Record<string, unknown>;
};
export type Cursor = { recognized_at: string; id: string };

export function newHistoryRow(song: Song, userId: string, id: string, now = new Date()): HistoryRow {
  return {
    id, user_id: userId, recognized_at: now.toISOString(),
    title: song.title, artist: song.artist, album: song.album,
    release_date: song.release_date, song_link: song.song_link,
    metadata: { status: 'success', result: { ...song } },
  };
}

export function isHistoryRow(value: unknown, userId: string): value is HistoryRow {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return false;
  const row = value as Record<string, unknown>;
  return row.user_id === userId && typeof row.id === 'string' &&
    typeof row.recognized_at === 'string' && typeof row.title === 'string' &&
    typeof row.artist === 'string';
}

export function mergeHistory(current: HistoryRow[], incoming: HistoryRow[], userId: string): HistoryRow[] {
  const rows = new Map<string, HistoryRow>();
  for (const row of [...current, ...incoming]) if (isHistoryRow(row, userId)) rows.set(row.id, row);
  return [...rows.values()].sort((a, b) =>
    b.recognized_at.localeCompare(a.recognized_at) || b.id.localeCompare(a.id));
}

export function excludeDeleted(rows: HistoryRow[], deletedIds: ReadonlySet<string>): HistoryRow[] {
  return rows.filter(row => !deletedIds.has(row.id));
}

export async function fetchHistory(client: SupabaseClient, userId: string, cursor?: Cursor,
                                   limit = 50): Promise<HistoryRow[]> {
  let query = client.from('recognitions')
    .select('id,user_id,recognized_at,title,artist,album,release_date,song_link,metadata')
    .eq('user_id', userId)
    .order('recognized_at', { ascending: false })
    .order('id', { ascending: false })
    .limit(limit);
  if (cursor) {
    query = query.or(`recognized_at.lt.${cursor.recognized_at},and(recognized_at.eq.${cursor.recognized_at},id.lt.${cursor.id})`);
  }
  const { data, error } = await query;
  if (error) throw error;
  return (data ?? []).filter((row): row is HistoryRow => isHistoryRow(row, userId));
}

export async function fetchHistoryCount(client: SupabaseClient, userId: string,
                                        excludedIds: ReadonlySet<string>): Promise<number> {
  let query = client.from('recognitions').select('id', { count: 'exact', head: true })
    .eq('user_id', userId);
  if (excludedIds.size) query = query.not('id', 'in', `(${[...excludedIds].join(',')})`);
  const { count, error } = await query;
  if (error) throw error;
  if (count === null) throw new Error('History count unavailable.');
  return count;
}

export async function insertHistory(client: SupabaseClient, row: HistoryRow): Promise<void> {
  const { error } = await client.from('recognitions').insert(row);
  if (!error) return;
  if (error.code !== '23505') throw error;
  const existing = await client.from('recognitions').select('id,user_id')
    .eq('id', row.id).eq('user_id', row.user_id).limit(1);
  if (existing.error || !existing.data?.length) throw error;
}

export async function deleteHistory(client: SupabaseClient, userId: string, id: string): Promise<void> {
  const { data, error } = await client.from('recognitions').delete()
    .eq('id', id).eq('user_id', userId).select('id');
  if (error) throw error;
  if (!data?.length) {
    const existing = await client.from('recognitions').select('id')
      .eq('id', id).eq('user_id', userId).limit(1);
    if (existing.error) throw existing.error;
    if (existing.data?.length) throw new Error('Cloud deletion is not enabled yet.');
  }
}
