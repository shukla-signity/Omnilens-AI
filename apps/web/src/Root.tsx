import { useEffect } from 'react'
import App from './App.tsx'
import { AuthPage } from './components/AuthPage'
import { useAuth } from './hooks/useAuth'
import { navigate, useRoute } from './hooks/useRoute'

/** The gate: the app is only mounted for a logged-in user (the API enforces the same). */
export function Root() {
  const { user, error, setUser, signOut } = useAuth()
  const route = useRoute()
  const onAuthPage = route.name === 'login' || route.name === 'signup'

  // Logged in on /login or /signup: go home. Any other URL (say /c/12) is kept, so logging
  // in from there lands on it.
  useEffect(() => {
    if (user && onAuthPage) navigate('/', { replace: true })
  }, [user, onAuthPage])

  if (error) return <p className="p-4 text-sm text-red-600">Could not reach the API: {error}</p>
  if (user === undefined) return <p className="p-4 text-sm text-zinc-500">Loading…</p>
  if (user === null) {
    const mode = route.name === 'signup' ? 'signup' : 'login'
    return <AuthPage key={mode} mode={mode} onDone={setUser} />
  }
  // `key`: a different user gets a brand new App, with none of the last one's state.
  return <App key={user.id} email={user.email} onLogout={() => void signOut()} />
}
