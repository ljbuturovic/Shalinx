import type { AppleProof } from './auth';

export type DeletionResult = { code: 'deleted'; appleRevocation: 'revoked' | 'manual_required' | 'not_linked' } |
  { code: 'pending' | 'reauthentication_required' | 'unavailable' };

export async function clearDeletedAccountLocal(userId: string, actions: {
  clearPending: (id: string) => Promise<unknown>;
  clearPendingDeletes: (id: string) => Promise<unknown>;
  signOut: () => Promise<unknown>;
  clearSavedSession: () => Promise<unknown>;
}): Promise<boolean> {
  // Attempt every cleanup action even if one store is temporarily unavailable.
  const results = await Promise.allSettled([
    actions.clearPending(userId), actions.clearPendingDeletes(userId),
    actions.signOut(), actions.clearSavedSession(),
  ]);
  return results.every(result => result.status === 'fulfilled');
}

export async function deleteAccount(token: string, url: string, key: string,
                                    appleProof: AppleProof | null, send: typeof fetch = fetch):
                                    Promise<DeletionResult> {
  try {
    const response = await send(`${url}/functions/v1/delete-account`, {
      method: 'POST', headers: { 'Content-Type': 'application/json', apikey: key,
        Authorization: `Bearer ${token}` }, body: JSON.stringify(appleProof ?? {}),
    });
    const value = await response.json() as Record<string, unknown>;
    if (value.version !== 1) return { code: 'unavailable' };
    if (response.status === 200 && value.code === 'deleted' &&
        ['revoked', 'manual_required', 'not_linked'].includes(String(value.apple_revocation))) {
      return { code: 'deleted', appleRevocation: value.apple_revocation as
        'revoked' | 'manual_required' | 'not_linked' };
    }
    if (value.code === 'reauthentication_required') return { code: 'reauthentication_required' };
    if (value.code === 'deletion_pending' || value.code === 'deletion_unconfirmed' ||
        value.code === 'deletion_not_started') return { code: 'pending' };
    return { code: 'unavailable' };
  } catch { return { code: 'unavailable' }; }
}
