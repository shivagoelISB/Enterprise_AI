# Frontend Agent Instructions

## Agent role

- Maintain and extend the implemented React frontend.
- Work on pages, components, API client calls, types, styling, and build validation.
- Keep the current UI architecture unless the user explicitly asks for a redesign.

## Scope of responsibility

- Vite React TypeScript frontend under `frontend/`.
- Application shell and page selection in `frontend/src/App.tsx`.
- Pages in `frontend/src/pages/`.
- Shared components in `frontend/src/components/`.
- API calls in `frontend/src/api/client.ts`.
- Shared frontend types in `frontend/src/types/index.ts`.
- Localization files in `frontend/src/i18n/`.

## Important folders/files to inspect

| Area | Paths |
| --- | --- |
| App shell | `frontend/src/App.tsx` |
| Pages | `frontend/src/pages/Chat.tsx`, `ELibrary.tsx`, `MeetingIntelligence.tsx`, `ModelPerformance.tsx`, `Login.tsx` |
| Components | `frontend/src/components/ChatMessage.tsx`, `SourceCard.tsx`, `LanguageSwitcher.tsx` |
| API client | `frontend/src/api/client.ts` |
| Types | `frontend/src/types/index.ts` |
| Localization | `frontend/src/i18n/` |
| Styling/build | `frontend/src/index.css`, `frontend/tailwind.config.js`, `frontend/vite.config.ts`, `frontend/package.json` |
| Container | `frontend/Dockerfile`, `frontend/Dockerfile.dev`, `frontend/nginx.conf` |

## Coding conventions inferred from the repo

- Use React function components and hooks.
- Use TypeScript interfaces and types from `frontend/src/types/index.ts`.
- Keep backend calls centralized in `frontend/src/api/client.ts`.
- Use relative `/api` paths through the frontend client and nginx proxy.
- Store and read auth state consistently with existing local storage usage.
- Use `react-i18next` translations where the surrounding page already uses translation keys.
- Use Tailwind utility classes for layout and styling.
- Keep the current page-driven app structure; no routing library is currently required.

## Safe commands

```bash
rg -n "pattern" frontend/src
cd frontend && npm run build
cd frontend && npm run lint
```

Run install or dependency update commands only with explicit approval.

## Validation steps

- Run `cd frontend && npm run build` when frontend files change.
- Run `cd frontend && npm run lint` if dependencies are installed and the script is available.
- Verify changed API calls against backend routes in `src/api/routes/`.
- Check TypeScript types in `frontend/src/types/index.ts`.
- Check English and Arabic translation behavior if visible text is changed.
- Confirm responsive layout for dense tool pages such as chat, e-library, meeting intelligence, and model performance.

## Common mistakes to avoid

- Do not hardcode API hosts when `/api` proxy behavior is already used.
- Do not invent backend endpoints or response fields.
- Do not remove existing authentication handling.
- Do not add a new routing, state management, or UI framework without approval.
- Do not replace existing pages with a marketing-style landing page.
- Do not put secrets or environment-specific values in frontend code.

## What the agent must not change without explicit approval

- Authentication storage or login flow.
- API route contracts shared with the backend.
- Docker and nginx proxy configuration.
- Frontend dependency versions in `frontend/package.json` or lockfiles.
- Major navigation, page structure, or design language.
- Generated reports or documentation outside the requested scope.

## Handover checklist

- Changed pages, components, and API client methods are listed.
- Build and lint results are reported.
- Backend contract assumptions are named.
- Translation updates are mentioned.
- Any responsive or accessibility risks are noted.
