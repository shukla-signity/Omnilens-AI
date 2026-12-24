# 0034: Web routing: hand-rolled History API hook

- **Date:** 2026-12-24
- **Phase:** P3.5
- **Status:** Accepted

## Context
Chats are now stored (P3.5 steps 2-4), but the web app has no URLs: everything is React state, so a refresh shows an empty screen and you can't return to an old chat by its address. We need `/` and `/c/:id` with working refresh, bookmarks and back/forward. nginx (`try_files ... /index.html`) and the Vite dev server already serve the app for unknown paths, so only the client side is missing.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| Hand-rolled History API | `useRoute()` hook: `pushState`, `popstate`, `useSyncExternalStore` | No dependency; shows how SPA routing works; enough for 2 routes | Routes parsed by hand; no nested layouts or loaders | Perfect | Medium |
| React Router v7 | Standard routing library | Industry default, nested routes, links | A dependency for 2 routes; several modes to learn | Fine | Medium |
| Hash routing | `/#/c/12` | No server fallback needed | Ugly URLs; the fallback already exists | Perfect | Low |

## Decision
We chose a **hand-rolled History API hook** (`src/hooks/useRoute.ts`): two routes, server fallback already in place, no new dependency.

## Consequences
- Easier: nothing to install; the whole router is one small file.
- Harder: each new route is parsed by hand.
- Revisit when routes go beyond a handful or need nesting (P6 agent runs, P9 share pages): switch to React Router behind the same hook.

## What I learned
(Owner to write after step 5.)
