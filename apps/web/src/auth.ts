// Sign up, log in, log out (ADR 0037). The session lives in an HttpOnly cookie that the
// browser sends by itself on same-origin requests: this code never sees or stores a token.

export type User = { id: number; email: string }

/** Fired when any API call answers 401: the session ended, so show the login page. */
export const UNAUTHORIZED = 'omnilens:unauthorized'

async function userFrom(resp: Response): Promise<User> {
  if (resp.ok) return (await resp.json()) as User
  let detail: unknown
  try {
    detail = ((await resp.json()) as { detail?: unknown }).detail
  } catch {
    // not JSON (for example nginx's rate-limit page)
  }
  if (resp.status === 429) throw new Error('Too many attempts. Wait a minute and try again.')
  // A validation error (422) is a list; its first message is the useful part.
  if (Array.isArray(detail)) throw new Error(String((detail[0] as { msg?: string }).msg))
  throw new Error(typeof detail === 'string' ? detail : `${resp.status} ${resp.statusText}`)
}

const post = (path: string, body: object) =>
  fetch(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }).then(userFrom)

export const login = (email: string, password: string) =>
  post('/api/auth/login', { email, password })

export const signup = (email: string, password: string, inviteCode: string) =>
  post('/api/auth/signup', { email, password, invite_code: inviteCode })

/** The logged-in user, or null. */
export async function currentUser(signal?: AbortSignal): Promise<User | null> {
  const resp = await fetch('/api/auth/me', { signal })
  return resp.status === 401 ? null : userFrom(resp)
}

export async function logout(): Promise<void> {
  const resp = await fetch('/api/auth/logout', { method: 'POST' })
  if (!resp.ok) throw new Error(`Could not log out (${resp.status})`)
}
