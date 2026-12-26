# 0025: Web PDF viewer: react-pdf

- **Date:** 2026-12-18
- **Phase:** P2
- **Status:** Accepted

## Context
Citations will carry a bounding box. The UI must show the page and draw a highlight over the cited region.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| react-pdf (pdf.js) | React wrapper over Mozilla's pdf.js | Renders pages to canvas, so we can overlay a box and jump to a page | One more npm dependency; worker file setup | Free | High |
| Browser `<iframe>` | Native PDF viewer | Zero code | Cannot draw overlays; limited page control | Free | Low |

## Decision
We chose **react-pdf**. The overlay is a positioned element over the rendered page, scaled from the stored bounding box.

## Consequences
- What gets easier: highlight the cited box, jump to a page.
- What gets harder / what we give up: bundle size; pdf.js worker config under Vite and nginx.
- When we'd revisit this: if bundle size or rendering problems hurt.

## What I learned
_To fill in, in your own words: why do bbox coordinates need converting between PDF space and screen space?_
