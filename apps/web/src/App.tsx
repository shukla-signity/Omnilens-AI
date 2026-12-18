import { useEffect, useState } from 'react'
import { fetchHello, type Hello } from './api'

type State =
  | { kind: 'loading' }
  | { kind: 'ok'; data: Hello }
  | { kind: 'error'; message: string }

function App() {
  const [state, setState] = useState<State>({ kind: 'loading' })

  useEffect(() => {
    // AbortController cancels the request if the component unmounts
    // (React StrictMode mounts twice in development).
    const controller = new AbortController()
    fetchHello(controller.signal)
      .then((data) => setState({ kind: 'ok', data }))
      .catch((err: unknown) => {
        if (controller.signal.aborted) return
        const message = err instanceof Error ? err.message : String(err)
        setState({ kind: 'error', message })
      })
    return () => controller.abort()
  }, [])

  return (
    <main>
      <h1>OmniLens AI</h1>
      {state.kind === 'loading' && <p>Contacting the API…</p>}
      {state.kind === 'ok' && (
        <>
          <p className="ok">{state.data.message}</p>
          <dl>
            <dt>Postgres</dt>
            <dd>{state.data.postgres}</dd>
            <dt>pgvector</dt>
            <dd>{state.data.pgvector}</dd>
          </dl>
        </>
      )}
      {state.kind === 'error' && (
        <p className="error" role="alert">
          Could not reach the API: {state.message}
        </p>
      )}
    </main>
  )
}

export default App
