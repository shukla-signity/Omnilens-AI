import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  // tailwindcss(): scans our files for utility classes and emits only the CSS that is used (ADR 0026).
  plugins: [react(), tailwindcss()],
  server: {
    // ADR 0009: the browser only talks to this dev server's origin.
    // Requests to /api/* are forwarded to the API with the /api prefix removed,
    // e.g. /api/hello -> http://localhost:8000/hello. nginx does the same in Compose.
    proxy: {
      '/api': {
        target: process.env.API_URL ?? 'http://localhost:8000',
        rewrite: (path) => path.replace(/^\/api/, ''),
      },
    },
  },
})
