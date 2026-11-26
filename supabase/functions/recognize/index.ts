import { createClient, type SupabaseClient } from 'npm:@supabase/supabase-js@2'
import { bearerJwt, createRecognitionHandler } from './core.js'

function projectKey(dictionaryName: string, fallbackName: string): string {
  const dictionary = Deno.env.get(dictionaryName)
  if (dictionary) {
    const parsed = JSON.parse(dictionary)
    return typeof parsed?.default === 'string' ? parsed.default : ''
  }
  return Deno.env.get(fallbackName) || ''
}

function response(status: number, code: string): Response {
  return Response.json({ version: 1, code }, { status })
}

export default {
  async fetch(request: Request): Promise<Response> {
    // The platform also verifies JWTs (supabase/config.toml). Do not treat its
    // compatibility acceptance of a publishable key as user authentication.
    const jwt = bearerJwt(request)
    if (!jwt) return response(401, 'unauthorized')

    let url: string, publishable: string, secret: string
    try {
      url = Deno.env.get('SUPABASE_URL') || ''
      publishable = projectKey('SUPABASE_PUBLISHABLE_KEYS', 'SUPABASE_PUBLISHABLE_KEY')
      secret = projectKey('SUPABASE_SECRET_KEYS', 'SUPABASE_SECRET_KEY') ||
        Deno.env.get('SUPABASE_SERVICE_ROLE_KEY') || ''
      if (!url || !publishable || !secret) return response(503, 'unavailable')
    } catch (_) {
      return response(503, 'unavailable')
    }

    const options = { auth: { persistSession: false, autoRefreshToken: false } }
    let userId: string
    let admin: SupabaseClient
    try {
      const authClient = createClient(url, publishable, options)
      // getUser asks Supabase Auth to validate the token. This also supports
      // legacy HS256 sessions, which the JWKS-only server wrapper rejects.
      const { data, error } = await authClient.auth.getUser(jwt)
      if (error || !data?.user?.id) return response(401, 'unauthorized')
      userId = data.user.id
      admin = createClient(url, secret, options)
    } catch (_) {
      return response(503, 'unavailable')
    }

    const token = Deno.env.get('AUDD_API_TOKEN') || ''
    const reserve = async (verifiedUserId: string, requestId: string) => {
      const { data, error } = await admin.rpc('reserve_recognition', {
        p_user_id: verifiedUserId,
        p_request_id: requestId,
      })
      if (error || !Array.isArray(data) || data.length !== 1) throw new Error('quota unavailable')
      return data[0]
    }
    let endpoint = 'https://api.audd.io/'
    const localMock = Deno.env.get('SHALINX_MOCK_AUDD_URL') || ''
    if (!Deno.env.get('DENO_DEPLOYMENT_ID') &&
        /^http:\/\/(localhost|127\.0\.0\.1|host\.docker\.internal):[0-9]+\/$/.test(localMock)) {
      endpoint = localMock
    }
    const upstream = (form: FormData) => fetch(endpoint, {
      method: 'POST', body: form, redirect: 'error', signal: AbortSignal.timeout(20_000),
    })
    return createRecognitionHandler({ reserve, upstream, token, userId })(request)
  },
}
