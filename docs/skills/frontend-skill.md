# Frontend Skill

## Purpose
- Help future coding agents inspect, document, or safely update the React/Vite frontend for this repository.
- Keep frontend work consistent with the implemented app shell, API client, page structure, i18n, and Docker/nginx setup.
- Agents must not invent features or rewrite architecture unless explicitly asked.

## When to use this skill
- Creating frontend documentation or UI handover notes.
- Updating existing frontend pages/components.
- Debugging API-client mismatches.
- Adding UI states for existing backend routes.
- Checking i18n behavior or frontend deployment config.

## Inputs required
- Specific page/component/workflow to inspect or update.
- Whether code changes are requested or documentation only.
- Backend route or data type involved, if known.
- Required output path if generating docs.

## Step-by-step workflow
1. Confirm whether the request is documentation-only or code-changing.
2. Inspect app shell and view state in `frontend/src/App.tsx`.
3. Inspect relevant page under `frontend/src/pages/`.
4. Inspect shared client functions in `frontend/src/api/client.ts`.
5. Inspect shared types in `frontend/src/types/index.ts`.
6. If text or labels change, inspect i18n files:
   - `frontend/src/i18n/locales/en.json`
   - `frontend/src/i18n/locales/ar.json`
7. Verify the backend route implementation under `src/api/routes/`.
8. If deployment behavior matters, inspect:
   - `frontend/nginx.conf`
   - `frontend/vite.config.ts`
   - `frontend/Dockerfile`
9. For documentation tasks, describe implemented UI only.
10. For code tasks, keep edits scoped and validate build/lint if safe.

## Files/folders to inspect
| Area | Paths |
|---|---|
| App shell | `frontend/src/App.tsx` |
| Pages | `frontend/src/pages/Chat.tsx`, `ELibrary.tsx`, `MeetingIntelligence.tsx`, `ModelPerformance.tsx`, `Login.tsx` |
| Components | `frontend/src/components/ChatMessage.tsx`, `SourceCard.tsx`, `LanguageSwitcher.tsx` |
| API client | `frontend/src/api/client.ts` |
| Types | `frontend/src/types/index.ts` |
| Styling | `frontend/src/index.css`, `frontend/tailwind.config.js` |
| I18n | `frontend/src/i18n/index.ts`, `frontend/src/i18n/locales/*.json` |
| Build/deploy | `frontend/package.json`, `frontend/vite.config.ts`, `frontend/nginx.conf`, `frontend/Dockerfile`, `frontend/Dockerfile.dev` |
| Backend routes | `src/api/routes/`, `src/api/schemas/` |

## Commands to run, if safe
```bash
rg -n "fetch\\(|/api/|localStorage|useState|useEffect|useTranslation|export async" frontend/src
rg -n "TODO|FIXME|console\\.error|throw new Error" frontend/src
cd frontend && npm run build
git status --short frontend docs
```

Run `npm run build` only when dependencies are already installed and no network install is required.

## Validation checklist
- UI behavior maps to actual backend routes in `src/api/routes/`.
- API client sends auth headers where the backend requires authentication.
- Types match backend response shapes.
- New or changed user-facing text is represented in both English and Arabic locale files when i18n is expected.
- SSE behavior remains compatible with `POST /api/query/stream`.
- No unrelated page redesigns are included.
- Frontend docs mention that Meeting Intelligence currently displays evaluation samples, not the full operational meeting workflow.

## Things not to do
- Do not replace the app with a new routing framework unless explicitly requested.
- Do not add new visual systems or major redesigns for documentation tasks.
- Do not hard-code secrets, tokens, or environment-specific URLs.
- Do not bypass `frontend/src/api/client.ts` for shared API calls without a good local reason.
- Do not claim UI functionality exists just because backend routes exist.
- Do not modify backend code while performing a frontend-only documentation request.

## Expected output format
- For documentation: Markdown with page/component overview, user flow, API dependencies, limitations, and validation notes.
- For code changes: concise patch scoped to frontend files, plus build/test result summary.
- For reviews: findings first, with file paths and line references.
