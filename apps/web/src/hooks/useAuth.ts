import { useCallback, useEffect, useState } from 'react'
import { errorText } from '../api'
import { currentUser, logout, UNAUTHORIZED, type User } from '../auth'

/** Who is logged in. `undefined` = still asking the API, `null` = nobody. */
export function useAuth() {
  const [user, setUser] = useState<User | null | undefined>(undefined)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    currentUser(controller.signal)
      .then(setUser)
      .catch((err: unknown) => {
        if (!controller.signal.aborted) setError(errorText(err))
      })
    const loggedOut = () => setUser(null)
    window.addEventListener(UNAUTHORIZED, loggedOut)
    return () => {
      controller.abort()
      window.removeEventListener(UNAUTHORIZED, loggedOut)
    }
  }, [])

  const signOut = useCallback(async () => {
    try {
      await logout()
      setUser(null)
    } catch (err) {
      window.alert(errorText(err))
    }
  }, [])

  return { user, error, setUser, signOut }
}
