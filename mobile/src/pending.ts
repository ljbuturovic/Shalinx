import type { SupabaseClient } from '@supabase/supabase-js';
import { isHistoryRow, insertHistory, type HistoryRow } from './history';
import { secureStorage } from './secureStorage';
import { pendingDeleteIds } from './deletions';

const key = (userId: string) => `pending-v1-${userId}`;

export async function pendingFor(userId: string): Promise<HistoryRow[]> {
  const value = await secureStorage.getItem(key(userId));
  if (!value) return [];
  try {
    const rows = JSON.parse(value) as unknown;
    return Array.isArray(rows) ? rows.filter((row): row is HistoryRow => isHistoryRow(row, userId)) : [];
  } catch { return []; }
}

export async function rememberPending(row: HistoryRow): Promise<void> {
  const rows = await pendingFor(row.user_id);
  if (!rows.some(existing => existing.id === row.id)) rows.push(row);
  await secureStorage.setItem(key(row.user_id), JSON.stringify(rows));
}

export async function clearPending(userId: string): Promise<void> {
  await secureStorage.removeItem(key(userId));
}

export async function forgetPending(userId: string, id: string): Promise<void> {
  await secureStorage.setItem(key(userId),
    JSON.stringify((await pendingFor(userId)).filter(row => row.id !== id)));
}

export async function flushPending(client: SupabaseClient, userId: string,
                                   stillCurrent: () => boolean): Promise<number> {
  const rows = await pendingFor(userId);
  let saved = 0;
  for (let i = 0; i < rows.length; i++) {
    if (!stillCurrent()) break;
    if ((await pendingDeleteIds(userId)).includes(rows[i].id)) {
      await secureStorage.setItem(key(userId), JSON.stringify(rows.slice(i + 1)));
      continue;
    }
    const auth = await client.auth.getUser();
    if (auth.error || auth.data.user?.id !== userId || !stillCurrent()) break;
    try { await insertHistory(client, rows[i]); } catch { break; }
    if (!stillCurrent()) break;
    saved++;
    await secureStorage.setItem(key(userId), JSON.stringify(rows.slice(i + 1)));
  }
  return saved;
}
