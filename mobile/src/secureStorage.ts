import * as SecureStore from 'expo-secure-store';
import { randomUUID } from 'expo-crypto';

// A Supabase session can exceed a single Keychain value's practical size.
const CHUNK = 1800;
const MAX_CHUNKS = 32;
const prefix = (key: string) => `shalinx-${key}`;
type Manifest = { generation: string; count: number };

export const secureStorage = {
  async getItem(key: string): Promise<string | null> {
    const manifestValue = await SecureStore.getItemAsync(prefix(key));
    if (!manifestValue) return null;
    let manifest: Manifest;
    try { manifest = JSON.parse(manifestValue) as Manifest; } catch { return null; }
    if (!manifest.generation || !Number.isInteger(manifest.count) ||
        manifest.count < 1 || manifest.count > MAX_CHUNKS) return null;
    const chunks: string[] = [];
    for (let i = 0; i < manifest.count; i++) {
      const value = await SecureStore.getItemAsync(`${prefix(key)}-${manifest.generation}-${i}`);
      if (value == null) return null;
      chunks.push(value);
    }
    return chunks.join('');
  },

  async setItem(key: string, value: string): Promise<void> {
    if (value.length > CHUNK * MAX_CHUNKS) throw new Error('Secure session is too large.');
    const name = prefix(key);
    const oldValue = await SecureStore.getItemAsync(name);
    let old: Manifest | null = null;
    try { old = oldValue ? JSON.parse(oldValue) as Manifest : null; } catch { /* ignore corrupt metadata */ }
    const generation = randomUUID();
    const count = Math.max(1, Math.ceil(value.length / CHUNK));
    for (let i = 0; i < count; i++) {
      await SecureStore.setItemAsync(`${name}-${generation}-${i}`, value.slice(i * CHUNK, (i + 1) * CHUNK));
    }
    await SecureStore.setItemAsync(name, JSON.stringify({ generation, count } satisfies Manifest));
    if (old?.generation && Number.isInteger(old.count) && old.count > 0 && old.count <= MAX_CHUNKS) {
      for (let i = 0; i < old.count; i++) {
        await SecureStore.deleteItemAsync(`${name}-${old.generation}-${i}`);
      }
    }
  },

  async removeItem(key: string): Promise<void> {
    const name = prefix(key);
    const oldValue = await SecureStore.getItemAsync(name);
    await SecureStore.deleteItemAsync(name);
    if (!oldValue) return;
    try {
      const old = JSON.parse(oldValue) as Manifest;
      if (old.generation && Number.isInteger(old.count) && old.count > 0 && old.count <= MAX_CHUNKS) {
        for (let i = 0; i < old.count; i++) await SecureStore.deleteItemAsync(`${name}-${old.generation}-${i}`);
      }
    } catch { /* invalid metadata has no discoverable chunks */ }
  },
};
