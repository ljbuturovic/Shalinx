import { createClient, type SupabaseClient } from 'npm:@supabase/supabase-js@2.119.2'
import { createRemoteJWKSet, decodeJwt, importPKCS8, jwtVerify, SignJWT } from 'npm:jose@6.1.3'
import { createDeletionHandler } from './core.js'
import { APPLE_ISSUER, revokeAppleCredential } from './apple.js'

const APPLE_JWKS = createRemoteJWKSet(new URL('https://appleid.apple.com/auth/keys'))

function projectKey(dictionaryName: string, fallbackName: string): string {
  const dictionary = Deno.env.get(dictionaryName)
  if (dictionary) {
    const parsed = JSON.parse(dictionary)
    return typeof parsed?.default === 'string' ? parsed.default : ''
  }
  return Deno.env.get(fallbackName) || ''
}

async function appleClientSecret(clientId: string): Promise<string | null> {
  const teamId = Deno.env.get('APPLE_TEAM_ID') || ''
  const keyId = Deno.env.get('APPLE_KEY_ID') || ''
  const privateKey = Deno.env.get('APPLE_SIGN_IN_PRIVATE_KEY') || ''
  if (!teamId || !keyId || !privateKey) return null
  const key = await importPKCS8(privateKey, 'ES256')
  return new SignJWT({})
    .setProtectedHeader({ alg: 'ES256', kid: keyId })
    .setIssuer(teamId).setSubject(clientId).setAudience(APPLE_ISSUER)
    .setIssuedAt().setExpirationTime('5m').sign(key)
}

async function revokeApple(user: { identities?: Array<Record<string, unknown>> },
                           authorizationCode: string, identityToken: string): Promise<boolean> {
  return revokeAppleCredential(user, authorizationCode, identityToken, {
    verifyIdentityToken: async (token: string, audience: string | string[]) => {
      const verified = await jwtVerify(token, APPLE_JWKS, { issuer: APPLE_ISSUER, audience })
      return verified.payload
    },
    clientSecret: appleClientSecret,
    send: fetch,
  })
}

function handler(url: string, publishable: string, secret: string) {
  const options = { auth: { persistSession: false, autoRefreshToken: false } }
  const authClient = createClient(url, publishable, options)
  const admin: SupabaseClient = createClient(url, secret, options)
  return createDeletionHandler({
    authenticate: async (jwt: string) => {
      const { data, error } = await authClient.auth.getUser(jwt)
      if (error || !data?.user?.id) return { user: null, claims: null }
      // getUser validates this exact JWT with Supabase Auth before claims are read.
      return { user: data.user, claims: decodeJwt(jwt) }
    },
    begin: async (userId: string, sessionId: string) => {
      const { error } = await admin.rpc('begin_account_deletion', {
        p_user_id: userId, p_session_id: sessionId,
      })
      if (error) throw new Error('Deletion could not be started')
    },
    revokeApple,
    deleteAuth: async (userId: string) => {
      const { error } = await admin.auth.admin.deleteUser(userId, false)
      if (error) throw new Error('Auth deletion failed')
    },
    confirmGone: async (userId: string) => {
      const { data, error } = await admin.auth.admin.getUserById(userId)
      if (!error) return !data?.user
      if (error.status === 404 || error.code === 'user_not_found') return true
      throw new Error('Auth deletion unconfirmed')
    },
  })
}

export default {
  async fetch(request: Request): Promise<Response> {
    let url: string, publishable: string, secret: string
    try {
      url = Deno.env.get('SUPABASE_URL') || ''
      publishable = projectKey('SUPABASE_PUBLISHABLE_KEYS', 'SUPABASE_PUBLISHABLE_KEY')
      secret = projectKey('SUPABASE_SECRET_KEYS', 'SUPABASE_SECRET_KEY') ||
        Deno.env.get('SUPABASE_SERVICE_ROLE_KEY') || ''
      if (!url || !publishable || !secret) throw new Error('Missing server configuration')
    } catch (_) {
      return Response.json({ version: 1, code: 'unavailable' }, { status: 503 })
    }
    return handler(url, publishable, secret)(request)
  },
}
