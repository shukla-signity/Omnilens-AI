# 0026: Web styling: Tailwind CSS v4

- **Date:** 2026-12-20
- **Phase:** P2
- **Status:** Accepted

## Context
The UI was one hand-written `index.css` (about 230 lines of global class names like `.viewer`, `.cite`, `.sources li.viewing`). It grew with every step, class names had to be kept in sync with the JSX by hand, there was no dark theme, and the layout (one column, then two) could not be redesigned without rewriting the stylesheet. The owner asked for a better UI built as React components with Tailwind CSS.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| **Tailwind CSS v4 + `@tailwindcss/vite`** | Small single-purpose utility classes written in the JSX (`flex gap-2 rounded-lg`); the build emits only the CSS that is used | Style lives next to the markup, so no class-name drift; built-in `dark:` variants and responsive prefixes; tiny output; official Vite plugin supports Vite 8 | Long `className` strings; one more build plugin | Free | High |
| Keep plain CSS (status quo) | Global hand-written classes | No dependency | Grows messy; no design tokens; dark mode and responsive rules are manual; the owner asked for Tailwind | Free | Low |
| Component library (MUI, or shadcn/ui + Radix) | Ready-made components | Fast to polish | Many dependencies or heavy bundle; hides the styling concepts being learned; look is hard to bend | Free | Medium |

## Decision
We chose **Tailwind CSS v4** with the official `@tailwindcss/vite` plugin. No component library and no icon library: the few icons we need are inline SVG in one file. Dark mode follows the operating system (`prefers-color-scheme`) through Tailwind's default `dark:` variant, so there is no theme state to manage.

## Consequences
- What gets easier: restyling a component means editing that component; light and dark themes sit side by side in the same `className`; unused styles never ship.
- What gets harder / what we give up: class strings are long, so we split the UI into small components (`Sidebar`, `Chat`, `SourceCard`, ...) rather than repeating them; contributors need to know the utility names.
- Tailwind v4 has no `tailwind.config.js`: theme tokens live in CSS (`@theme` in `src/index.css`). The Docker build is unchanged (`npm ci` + `npm run build`).
- When we'd revisit this: if we need many complex accessible widgets (comboboxes, dialogs); then add Radix primitives, still styled with Tailwind.

## What I learned
_To fill in, in your own words: why utility classes avoid the "which CSS rule is overriding which" problem that global stylesheets have, and what `dark:` does at build time._
