# Frontend Design

## Design goals
- Provide a compact authenticated enterprise workspace for chat, document catalog review, meeting evaluation fixtures, and model-performance dashboards.
- Keep frontend routing simple: one React SPA with internal view state, not URL-based routing.
- Support English and Arabic UI text through `react-i18next`.
- Stream RAG answers with source and lineage events while preserving a chat-style user experience.

## Component overview
| Area | Files | Design role |
|---|---|---|
| App shell | `frontend/src/App.tsx` | Auth gate, sidebar navigation, global role badge, view selection. |
| API client | `frontend/src/api/client.ts` | Typed fetch wrappers, auth headers, SSE parsing. |
| Chat | `frontend/src/pages/Chat.tsx`, `frontend/src/components/ChatMessage.tsx`, `frontend/src/components/SourceCard.tsx` | RAG conversation, model selector, hybrid/lineage selector, source display. |
| E-Library | `frontend/src/pages/ELibrary.tsx` | Document grid, filters, stats, drawer, translation, retention, duplicates. |
| Meeting fixtures | `frontend/src/pages/MeetingIntelligence.tsx` | Synthetic evaluation sample browsing and detail drawer. |
| Performance | `frontend/src/pages/ModelPerformance.tsx` | Classification, meeting, LLM ESG, promptfoo, and chunking dashboards. |
| I18n | `frontend/src/i18n/index.ts`, `frontend/src/i18n/locales/*.json` | English/Arabic resource loading. |
| Styling | `frontend/src/index.css`, `frontend/tailwind.config.js` | Tailwind-based utility styling. |
| Delivery | `frontend/nginx.conf`, `frontend/Dockerfile` | Static SPA plus `/api/` reverse proxy and SSE buffering disabled. |

## User flow
```mermaid
flowchart TD
  Start[Open frontend] --> HasToken{auth_token in localStorage?}
  HasToken -- no --> Login[Login page]
  Login --> Auth[POST /api/auth/login]
  Auth --> Store[Store token, username, role]
  HasToken -- yes --> Shell[Sidebar app shell]
  Store --> Shell
  Shell --> Chat[Chat]
  Shell --> Library[E-Library]
  Shell --> Meetings[Meeting fixture browser]
  Shell --> Perf[Model Performance]
```

## Data flow
- `frontend/src/api/client.ts` is the only shared API wrapper module.
- `authHeaders()` reads `auth_token` from `localStorage` and adds `Authorization` when present.
- `BASE_URL` is an empty string, so the app relies on Vite dev proxy or nginx `/api/` proxy.
- Chat uses `queryRagStream()` to read SSE-like `data: ...` lines from `fetch()` response streams.
- E-Library fetches document lists and expiring retention records on mount, then filters client-side.
- Meeting Intelligence fetches `/api/meetings/evaluation-samples` and filters client-side.
- Model Performance uses multiple API calls and local state for selected runs/models/tabs.

## Service interactions
| UI action | Client function | Backend route |
|---|---|---|
| Login | `login()` | `POST /api/auth/login` |
| Chat send | `queryRagStream()` | `POST /api/query/stream` |
| Model selector | `fetchAvailableModels()` | `GET /api/models/` |
| Document list | `fetchDocuments()` | `GET /api/documents/` |
| Duplicate check | `fetchDocumentDuplicates()` | `GET /api/documents/{doc_id}/duplicates` |
| Summary translation | `translateText()` | `POST /api/documents/translate` |
| Retention detail | `fetchDocumentRetention()` | `GET /api/compliance/retention/documents/{doc_id}` |
| Meeting fixtures | `fetchEvaluationMeetings()` | `GET /api/meetings/evaluation-samples` |
| Performance dashboards | `fetch*` metrics/evals functions | `/api/evals/*`, `/api/metrics/*` |

## Component interactions
```mermaid
flowchart LR
  App[App.tsx] --> Login[Login.tsx]
  App --> Chat[Chat.tsx]
  App --> ELibrary[ELibrary.tsx]
  App --> Meetings[MeetingIntelligence.tsx]
  App --> Performance[ModelPerformance.tsx]
  Chat --> ChatMessage[ChatMessage.tsx]
  ChatMessage --> SourceCard[SourceCard.tsx]
  App --> LanguageSwitcher[LanguageSwitcher.tsx]
  Chat --> ApiClient[api/client.ts]
  ELibrary --> ApiClient
  Meetings --> ApiClient
  Performance --> ApiClient
```

## Failure handling
- Login surfaces API error text or a generic login failure.
- Chat catches streaming failures and renders `chat.apiError`.
- Chat model fetching silently falls back to "Server default" if `/api/models/` fails.
- E-Library catches document/retention load errors by logging to console; duplicate and translation operations show local failure states.
- Meeting Intelligence shows a page-level load error when fixture retrieval fails.
- Model Performance maintains separate loading/error states for classification, meeting, ESG, promptfoo, and chunking sections.

## Security considerations
- JWT is stored in `localStorage`, which is simple but exposes tokens to XSS risk if a script injection occurs.
- The frontend displays role and sensitivity options, but real enforcement is in the backend.
- No route-level browser URL guards exist because navigation is internal component state.
- `frontend/nginx.conf` proxies `/api/` and disables buffering for SSE.
- Logout removes `auth_token`, `auth_username`, and `auth_role` from `localStorage`.

## Performance considerations
- The app uses direct React state and client-side filtering; document/meeting lists are loaded into memory.
- Chat streaming updates state as tokens arrive, which is responsive but can cause frequent React renders.
- Model Performance triggers multiple API calls depending on active tab and selected run/model.
- No virtualization is implemented for large grids/tables.
- No query caching library is implemented.

## Maintainability considerations
- Pages are organized by domain under `frontend/src/pages/`.
- Shared API types are imported from `frontend/src/types/index.ts`.
- API access is centralized in `frontend/src/api/client.ts`.
- UI state is local to page components, which keeps dependencies low but can make cross-page state sharing manual.
- i18n keys are separated into `frontend/src/i18n/locales/en.json` and `ar.json`.

## Known trade-offs
- Internal view state keeps navigation simple but means browser deep links/back-button page routing are not implemented.
- Client-side filtering is easy to reason about but depends on fetching full result sets.
- The UI uses Tailwind utility classes directly in components, improving locality but increasing component file length.
- The meeting page is currently designed as a fixture/evaluation browser, not an operational meeting management screen.

## Design observations / risks
- Several UI strings and icons in components are hard-coded rather than fully going through i18n resources.
- `fetchDocumentDuplicates()` does not send auth headers even though the backend can use role checks; if the backend later requires auth strictly, this call may fail.
- Frontend role/sensitivity gating is duplicated from backend constants, which can drift.
- Auth state is initialized from `localStorage` without validating `/api/auth/me` before rendering protected views.
- The API client relies on relative URLs; deployment must preserve `/api/` proxy behavior.
