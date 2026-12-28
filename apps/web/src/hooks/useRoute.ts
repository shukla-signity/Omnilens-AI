import { useSyncExternalStore } from 'react'

/**
 * A tiny router on the browser History API (ADR 0034). The screens:
 *   /         no chat open
 *   /c/:id    one chat
 *   /login, /signup    shown when nobody is logged in
 *
 * How it works: the URL is the state. `navigate` changes it with history.pushState (no page
 * load) and tells subscribers; the browser's back/forward buttons fire `popstate`, which we
 * also listen to. useSyncExternalStore re-renders the app whenever the path changes.
 * The server side is already handled: nginx and the Vite dev server answer unknown paths
 * with index.html, so a refresh on /c/12 loads the app, which then reads the path.
 */
export type Route = { name: 'home' } | { name: 'chat'; id: number } | { name: 'login' | 'signup' }

const listeners = new Set<() => void>()

function subscribe(onChange: () => void) {
  listeners.add(onChange)
  window.addEventListener('popstate', onChange)
  return () => {
    listeners.delete(onChange)
    window.removeEventListener('popstate', onChange)
  }
}

const getPath = () => window.location.pathname

export function parse(path: string): Route {
  if (path === '/login') return { name: 'login' }
  if (path === '/signup') return { name: 'signup' }
  const m = /^\/c\/(\d+)\/?$/.exec(path)
  return m ? { name: 'chat', id: Number(m[1]) } : { name: 'home' }
}

export function navigate(path: string, { replace = false } = {}) {
  if (path === window.location.pathname) return
  if (replace) window.history.replaceState(null, '', path)
  else window.history.pushState(null, '', path)
  listeners.forEach((l) => l())
}

export const chatPath = (id: number) => `/c/${id}`

export function useRoute(): Route {
  const path = useSyncExternalStore(subscribe, getPath)
  return parse(path)
}
