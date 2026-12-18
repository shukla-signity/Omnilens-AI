# apps/web

Vite + React + TypeScript single-page app (ADR 0002), npm (ADR 0010). A thin client: it renders and calls the API under `/api` (ADR 0009).

```bash
nvm use                # Node version from the repo's .nvmrc
npm ci                 # install exactly what package-lock.json says
npm run dev            # http://localhost:5173, proxies /api to http://localhost:8000
npm run build          # type-check + production build into dist/
```

In Docker Compose, nginx serves the built app on http://localhost:8080 and forwards `/api` to the API.
