# 0020: File uploads: python-multipart

- **Date:** 2026-12-18
- **Phase:** P1
- **Status:** Accepted

## Context
`POST /documents` receives a PDF as `multipart/form-data`. FastAPI's `UploadFile` requires the `python-multipart` package to parse that format.

## Options considered
| Option | What it is | Pros | Cons | Free-tier/laptop fit | Interview value |
|---|---|---|---|---|---|
| python-multipart | The parser FastAPI uses for form and file bodies | Required by FastAPI for `UploadFile`; streams large files to disk | One more dependency | Light | Low |
| Raw request body upload | Send the PDF bytes as the body with `Content-Type: application/pdf` | No extra dependency | Loses the filename and the browser's standard form handling | Light | Low |

## Decision
We chose **python-multipart**: it is the supported, standard way to accept file uploads in FastAPI.

## Consequences
- What gets easier: `UploadFile` with filename and content type; standard HTML/`fetch` `FormData` uploads.
- What gets harder / what we give up: nothing significant. We still enforce our own size cap and check the file really is a PDF.
- When we'd revisit this: not expected.

## What I learned
_To fill in, in your own words: what is multipart/form-data and why can't you send a file as JSON?_
