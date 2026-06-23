# Document Intelligence — Frontend

The web client for [Document Intelligence](../README.md): a Next.js (App Router)
app for uploading documents, asking questions over an SSE chat, and viewing
answers with **clickable citations** that highlight the exact source passage.

See the [root README](../README.md) for the full-stack overview and
[CLAUDE.md](../CLAUDE.md) for architecture and the design-system conventions.

## Stack

- **Next.js 16** (App Router) + **React 19**
- **Tailwind v4** with semantic design tokens (light/dark, class-based)
- **Zustand** for conversation/UI state
- **react-pdf** for the PDF viewer + bbox highlight overlay
- **framer-motion** (≤300ms, reduced-motion aware), **lucide-react** icons
- **next-intl** for i18n

## Development

```bash
npm install
npm run dev      # → http://localhost:3000
```

The client talks to the backend API at `NEXT_PUBLIC_API_URL` (default
`http://localhost:8000`). With auth enabled it also reads
`NEXT_PUBLIC_SUPABASE_URL` / `NEXT_PUBLIC_SUPABASE_ANON_KEY` /
`NEXT_PUBLIC_AUTH_REQUIRED`. In Docker these are **build args** baked into the
client bundle, so they must be browser-facing URLs.

Run the backend, worker, Redis, and database alongside it — see the
[root README](../README.md#quick-start-local-no-auth).

## Scripts

```bash
npm run dev      # dev server
npm run build    # production build (output: "standalone")
npm run start    # serve the production build
npm run lint     # eslint
npm test         # vitest
```

## Key files

- `app/page.tsx` — responsive 3-pane shell (sidebar | chat | viewer)
- `app/components/{Sidebar,Chat,DocumentViewer}.tsx` — the three panes
- `app/components/PdfView.tsx` — react-pdf viewer + bbox highlight overlay
- `app/components/{AuthProvider,AuthGate}.tsx` — session context + login gate
- `app/components/ui/` — primitives (Button, Toast, Skeleton, Spinner, …)
- `app/lib/supabase.ts` — browser Auth client + `authHeaders()`
- `app/globals.css` — design tokens, class-based dark mode, keyframes

## Conventions

This is a customized Next.js setup — **APIs and conventions may differ from
upstream**; consult `node_modules/next/dist/docs/` before writing code. For UI
work, follow the design-system rules in [CLAUDE.md](../CLAUDE.md): semantic color
tokens (no hardcoded `neutral-*`/`blue-*`), the in-house primitives, and
accessibility (focus-visible rings, `aria-label`s, `aria-live` streaming region).
