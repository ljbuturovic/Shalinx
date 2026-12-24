import assert from 'node:assert/strict';
import test from 'node:test';
import type { SupabaseClient } from '@supabase/supabase-js';
import { deleteHistory, excludeDeleted, fetchHistoryCount, isHistoryRow, mergeHistory, newHistoryRow } from '../history';

const song = { title: 'Kao i jučer', artist: 'Azra', album: null,
  release_date: '1981', song_link: 'https://lis.tn/test' };

test('history mapping preserves owner, UTC, Unicode and metadata', () => {
  const row = newHistoryRow(song, 'user-a', 'event-a', new Date('2026-11-27T12:00:00Z'));
  assert.equal(row.user_id, 'user-a');
  assert.equal(row.recognized_at, '2026-11-27T12:00:00.000Z');
  assert.equal(row.metadata.status, 'success');
  assert.equal(row.title, 'Kao i jučer');
});

test('account-scoped merge rejects other owners and deduplicates IDs', () => {
  const own = newHistoryRow(song, 'user-a', 'event-a');
  const other = newHistoryRow(song, 'user-b', 'event-b');
  assert.equal(isHistoryRow(other, 'user-a'), false);
  assert.deepEqual(mergeHistory([own], [own, other], 'user-a'), [own]);
});

test('pending deletion hides only the selected event, including duplicate songs', () => {
  const first = newHistoryRow(song, 'user-a', 'event-a');
  const second = newHistoryRow(song, 'user-a', 'event-b');
  assert.deepEqual(excludeDeleted([first, second], new Set(['event-a'])), [second]);
});

test('full history count is account scoped and excludes locally hidden rows', async () => {
  const filters: string[] = [];
  const query = {
    eq(name: string, value: string) { filters.push(`${name}=${value}`); return this; },
    not(name: string, operator: string, value: string) {
      filters.push(`${name}.${operator}.${value}`); return this;
    },
    then(resolve: (value: { count: number; error: null }) => void) {
      resolve({ count: 75, error: null });
    },
  };
  const client = { from(name: string) {
    assert.equal(name, 'recognitions');
    return { select(columns: string, options: { count: string; head: boolean }) {
      assert.equal(columns, 'id');
      assert.deepEqual(options, { count: 'exact', head: true });
      return query;
    } };
  } } as unknown as SupabaseClient;
  assert.equal(await fetchHistoryCount(client, 'user-a', new Set(['event-a'])), 75);
  assert.deepEqual(filters, ['user_id=user-a', 'id.in.(event-a)']);
});

test('cloud deletion filters by both owner and event ID', async () => {
  const filters: [string, string][] = [];
  const query = {
    eq(name: string, value: string) {
      filters.push([name, value]);
      return this;
    },
    select(name: string) { assert.equal(name, 'id'); return this; },
    then(resolve: (value: { data: { id: string }[]; error: null }) => void) {
      resolve({ data: [{ id: 'event-a' }], error: null });
    },
  };
  const client = { from(name: string) {
    assert.equal(name, 'recognitions');
    return { delete: () => query };
  } } as unknown as SupabaseClient;
  await deleteHistory(client, 'user-a', 'event-a');
  assert.deepEqual(filters, [['id', 'event-a'], ['user_id', 'user-a']]);
});

test('cloud deletion remains pending if a visible row was not removed', async () => {
  const client = { from() { return {
    delete() { return { eq() { return this; }, select: async () => ({ data: [], error: null }) }; },
    select() { return {
      eq() { return this; },
      limit: async () => ({ data: [{ id: 'event-a' }], error: null }),
    }; },
  }; } } as unknown as SupabaseClient;
  await assert.rejects(deleteHistory(client, 'user-a', 'event-a'), /not enabled/);
});
