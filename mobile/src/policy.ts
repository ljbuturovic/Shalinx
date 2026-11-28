import type { SupabaseClient } from '@supabase/supabase-js';

export type PolicyStatus = { version: string; accepted: boolean; enforcementEnabled: boolean };

export async function fetchPolicyStatus(client: SupabaseClient): Promise<PolicyStatus> {
  const { data, error } = await client.rpc('account_policy_status');
  if (error || !Array.isArray(data) || data.length !== 1 ||
      typeof data[0]?.policy_version !== 'string' || !data[0].policy_version)
    throw new Error('Policy status is unavailable. Check your connection and try again.');
  return { version: data[0].policy_version, accepted: data[0].accepted === true,
    enforcementEnabled: data[0].enforcement_enabled === true };
}

export async function acceptPolicy(client: SupabaseClient, userId: string, version: string,
                                   confirmations: { age: boolean; terms: boolean; privacy: boolean }) {
  if (!userId || !version || !confirmations.age || !confirmations.terms || !confirmations.privacy)
    throw new Error('Confirm age 16+, the Terms and the Privacy Policy first.');
  const { error } = await client.rpc('accept_account_policy', {
    p_expected_user_id: userId, p_policy_version: version, p_age_16_plus: true,
    p_terms_accepted: true, p_privacy_acknowledged: true,
  });
  if (error) throw new Error('Could not save acceptance. Check your connection and try again.');
  const status = await fetchPolicyStatus(client);
  if (!status.accepted || status.version !== version)
    throw new Error('Acceptance could not be confirmed. Please try again.');
  return status;
}
