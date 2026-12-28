import { useState, type FormEvent, type InputHTMLAttributes } from 'react'
import { errorText } from '../api'
import { login, signup, type User } from '../auth'
import { navigate } from '../hooks/useRoute'

function Field({ label, ...input }: { label: string } & InputHTMLAttributes<HTMLInputElement>) {
  return (
    <label className="block text-sm font-medium">
      {label}
      <input
        required
        {...input}
        className="mt-1 w-full rounded-lg border border-zinc-300 bg-white px-3 py-2 font-normal outline-none focus:border-accent dark:border-zinc-700 dark:bg-zinc-900 dark:focus:border-indigo-400"
      />
    </label>
  )
}

/** The login page, and with `mode="signup"` the sign up page. */
export function AuthPage({ mode, onDone }: { mode: 'login' | 'signup'; onDone: (u: User) => void }) {
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [inviteCode, setInviteCode] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const creating = mode === 'signup'

  async function onSubmit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      onDone(await (creating ? signup(email, password, inviteCode) : login(email, password)))
    } catch (err) {
      setError(errorText(err))
      setBusy(false)
    }
  }

  return (
    <main className="flex min-h-dvh items-center justify-center bg-slate-50 p-4 text-zinc-900 dark:bg-zinc-950 dark:text-zinc-100">
      <form onSubmit={(e) => void onSubmit(e)} className="w-full max-w-sm space-y-4">
        <h1 className="text-2xl font-semibold tracking-tight">
          {creating ? 'Create your account' : 'Log in to OmniLens AI'}
        </h1>
        <Field
          label="Email"
          type="email"
          autoComplete="email"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
        />
        <Field
          label={creating ? 'Password (at least 8 characters)' : 'Password'}
          type="password"
          autoComplete={creating ? 'new-password' : 'current-password'}
          minLength={creating ? 8 : 1}
          maxLength={128}
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
        {creating && (
          <Field
            label="Invite code"
            type="text"
            autoComplete="off"
            value={inviteCode}
            onChange={(e) => setInviteCode(e.target.value)}
          />
        )}
        {error && (
          <p
            role="alert"
            className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700 dark:bg-red-500/10 dark:text-red-300"
          >
            {error}
          </p>
        )}
        <button
          type="submit"
          disabled={busy}
          className="w-full cursor-pointer rounded-lg bg-accent px-3 py-2 font-medium text-white transition-colors hover:bg-indigo-700 disabled:cursor-wait disabled:opacity-60 dark:bg-indigo-500 dark:hover:bg-indigo-400"
        >
          {creating ? 'Sign up' : 'Log in'}
        </button>
        <p className="text-center text-sm text-zinc-500 dark:text-zinc-400">
          {creating ? 'Already have an account? ' : 'No account yet? '}
          <button
            type="button"
            onClick={() => navigate(creating ? '/login' : '/signup')}
            className="cursor-pointer font-medium text-accent hover:underline dark:text-indigo-300"
          >
            {creating ? 'Log in' : 'Sign up'}
          </button>
        </p>
      </form>
    </main>
  )
}
