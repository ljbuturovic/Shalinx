import type { SupabaseClient } from '@supabase/supabase-js';
import { deleteHistory } from './history';
import { secureStorage } from './secureStorage';

const key = (userId: string) => `pending-delete-v1-${userId}`;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export async function pendingDeleteIds(userId: string): Promise<string[]> {
  const raw = await secureStorage.getItem(key(userId));
  if (!raw) return [];
  try {
    const values = JSON.parse(raw) as unknown;
    return Array.isArray(values) ? values.filter((id): id is string => typeof id === 'string' && UUID.test(id)) : [];
  } catch { return []; }
}

export async function clearPendingDeletes(userId: string): Promise<void> {
  await secureStorage.removeItem(key(userId));
}

export async function rememberDelete(userId: string, id: string): Promise<void> {
  if (!UUID.test(id)) throw new Error('Invalid recognition ID.');
  const ids = await pendingDeleteIds(userId);
  if (!ids.includes(id)) ids.push(id);
  await secureStorage.setItem(key(userId), JSON.stringify(ids));
}

export async function forgetDelete(userId: string, id: string): Promise<void> {
  await secureStorage.setItem(key(userId),
    JSON.stringify((await pendingDeleteIds(userId)).filter(value => value !== id)));
}

export async function flushPendingDeletes(client: SupabaseClient, userId: string,
                                          stillCurrent: () => boolean): Promise<number> {
  let deleted = 0;
  for (const id of await pendingDeleteIds(userId)) {
    if (!stillCurrent()) break;
    const auth = await client.auth.getUser();
    if (auth.error || auth.data.user?.id !== userId || !stillCurrent()) break;
    try { await deleteHistory(client, userId, id); } catch { break; }
    if (!stillCurrent()) break;
    await forgetDelete(userId, id);
    deleted++;
  }
  return deleted;
}
