# Enterprise AI Platform — Frontend UI Report

**Source directory:** `frontend/src`  
**Generated:** 2026-05-22

---

## 1. Directory Structure

```
frontend/src/
├── App.tsx                        # Root layout, routing, auth state
├── main.tsx                       # React 18 entry point
├── index.css                      # Global styles, font configuration
├── types/
│   └── index.ts                   # All shared TypeScript interfaces
├── api/
│   └── client.ts                  # Centralized API client
├── i18n/
│   ├── index.ts                   # i18next configuration
│   └── locales/
│       ├── en.json                # English translation strings
│       └── ar.json                # Arabic translation strings
├── components/
│   ├── ChatMessage.tsx            # Single message bubble with sources
│   ├── LanguageSwitcher.tsx       # EN / AR toggle button pair
│   └── SourceCard.tsx             # Citation display card
└── pages/
    ├── Login.tsx                  # Username / password form
    ├── Chat.tsx                   # RAG chat interface
    ├── ELibrary.tsx               # Document library with compliance features
    ├── MeetingIntelligence.tsx    # Evaluation meeting browser
    └── ModelPerformance.tsx       # Multi-tab metrics dashboard
```

---

## 2. Component Hierarchy

```
App
├── Login                          ← shown when no auth token in localStorage
└── Authenticated layout
    ├── Sidebar (w-14, slate-900)  ← navigation + user avatar
    ├── User badge (top-right)     ← username + role chip
    ├── LanguageSwitcher           ← visible on all pages except Chat (has its own)
    └── Page view (routed by activeView state)
        ├── Chat
        │   ├── LanguageSwitcher
        │   ├── Sidebar (w-60, controls)
        │   └── ChatMessage[]
        │       └── SourceCard
        ├── ELibrary
        │   ├── StatsBar
        │   ├── Filter bar (search + type + sensitivity)
        │   ├── DocumentCard[] (grid)
        │   └── DocumentDrawer (right slide-over)
        ├── MeetingIntelligence
        │   ├── StatsBar
        │   ├── Filter bar (search + speaker + type + language)
        │   ├── MeetingCard[] (grid)
        │   └── MeetingDrawer (right slide-over)
        └── ModelPerformance
            ├── Main tab bar (Search / E-Library / Meeting / Metrics)
            ├── PromptfooMetricsDashboard   [Search tab]
            ├── ClassificationMetricsDashboard  [E-Library tab]
            ├── MeetingIntelligenceDashboard    [Meeting tab]
            └── Metrics sub-tabs
                ├── EsgMetricsDashboard
                ├── PromptfooMetricsDashboard (reused)
                └── ChunkingMetricsDashboard
```

---

## 3. Page-by-Page Breakdown

### 3.1 Login (`pages/Login.tsx`)

**Purpose:** Authenticate a user and obtain a bearer token.

**What is shown:**
- Username and password inputs with validation error display.
- "Test Accounts" helper section with one-click fill buttons for five demo personas: `shiva`, `krishnan` (Executive), `yash` (Compliance), `navneet` (IT Admin), `parul` (General). Password for each is `<username>123`.

**Behaviour:**
- On submit calls `POST /api/auth/login`.
- On success stores `auth_token`, `username`, `role`, `department`, `is_superuser` in `localStorage`.
- Calls the `onLogin` callback in `App.tsx` which flips the authenticated state and redirects to the Chat page.

---

### 3.2 Chat (`pages/Chat.tsx`)

**Purpose:** Conversational RAG interface over the document and meeting corpus.

**What is shown:**
| Area | Content |
|---|---|
| Left sidebar (w-60) | Search mode toggle, model selector, top-K slider (1–15), show/hide sources toggle, clear chat button |
| Main area (hero state) | Branded heading + three example questions in both languages |
| Main area (active) | Scrollable message thread |
| Bottom bar | RTL-aware textarea + send button + character count |
| Top-left | LanguageSwitcher |

**Message types:**
- **User messages** — right-aligned, blue background.
- **Assistant messages** — left-aligned, white card with optional model badge, animated 3-dot spinner while streaming.
- Sources panel (collapsible) rendered via `SourceCard`.
- Lineage panel (lineage search mode) shows up to 6 edges sorted by composite relationship score with full score breakdown.

**Data flow:**
1. User submits → `queryRagStream()` opens a streaming POST to `/api/query/stream`.
2. Server sends SSE events: `sources → lineage → token (×N) → done`.
3. Each `token` event appends to the current assistant message in state (incremental render).
4. On `done` the loading flag clears.

**Interactions with other components:**
- Uses `ChatMessage` and `SourceCard` for rendering.
- Uses `LanguageSwitcher` (mounted in this page, not via `App`).
- Passes `role` from `localStorage` on every query for server-side RBAC filtering.

---

### 3.3 E-Library (`pages/ELibrary.tsx`)

**Purpose:** Browse, search, and inspect documents with compliance metadata.

**What is shown:**
| Area | Content |
|---|---|
| Stats bar | Total docs · doc type counts · sensitive docs count · expiring docs count |
| Filter bar | Text search, doc-type dropdown, sensitivity-level dropdown |
| Document grid | Cards with type badge, sensitivity badge, language badge, title, summary excerpt, first 4 keywords |
| Document drawer | Full detail slide-over (see below) |

**DocumentDrawer sections:**
1. **Header** — title + badge row + close button.
2. **Translate** — button to translate `brief_summary` via `POST /api/documents/translate`; toggles between original and translated text; result is cached after first fetch.
3. **Summary** — text block with `dir="rtl"` applied automatically when content is Arabic.
4. **Keywords** — blue badge list.
5. **Entities** — gray badge list.
6. **Retention Policy** — policy name, retention days, applied date, expiry date; amber highlight if expiry is within one year.
7. **File Info** — MinIO key, file size, MIME type.
8. **Duplicate Detection** — click-to-load; shows matched documents with similarity percentage and match type.

**RBAC enforcement (client-side):**
```
executive  → public · internal · confidential · restricted
compliance → public · internal · confidential
analyst    → public · internal · confidential
it_admin   → public · internal · confidential
general    → public · internal
```
If the selected sensitivity filter exceeds the user's allowed levels, a lock icon and explanation are shown instead of results. The role is also forwarded to the server on every query.

---

### 3.4 Meeting Intelligence (`pages/MeetingIntelligence.tsx`)

**Purpose:** Browse evaluation meeting records with full NLP analysis outputs.

**What is shown:**
| Area | Content |
|---|---|
| Stats bar | Meeting count · meeting types · unique speakers · action items total · decisions total |
| Filter bar | Text search, speaker filter, meeting type filter, language filter |
| Meeting grid | Cards with type badge, language flag, title, summary preview, speaker list, duration, action item / decision counts |
| Meeting drawer | Full detail slide-over |

**MeetingDrawer sections:**
1. Summary.
2. Speakers — label + deduplicated designation list.
3. Key Decisions — each with `source_quote` highlighted.
4. Action Items — same structure.
5. Open Questions — same structure.
6. Analysis Info — duration, model name, MinIO key.

---

### 3.5 Model Performance (`pages/ModelPerformance.tsx`)

**Purpose:** Comprehensive evaluation metrics dashboard across all four platform modules.

#### Main tabs

| Tab | Content |
|---|---|
| **AI Search** | Promptfoo RAG eval: run selector, pass rate, score, latency p50/p95, breakdown tables by category/role/model, failure examples |
| **AI E-Library** | Classification metrics: accuracy/precision/recall/F1, two confusion matrices (doc type × sensitivity), NER scores, keyword extraction scores, summarization scores, multi-model comparison table |
| **Meeting Intelligence** | Per-run F1 scores for decisions, action items, open questions; speaker attribution accuracy; quote support rate; breakdown tables by language/noise/meeting type; failure examples |
| **Metrics** | Three sub-tabs (ESG · Promptfoo · Chunking) |

#### Metrics sub-tabs

**ESG (Energy & Sustainability):**
- Filters: task type, model name, provider, time window (24 h / 7 d / 30 d).
- Cards: LLM calls, total tokens, energy (Wh), CO2e (g), latency p50/p95, failure rate.
- Breakdown table, top-12 run table, top-12 document table.

**Chunking:**
- Run selector showing winning strategy.
- Strategy cards ordered by overall score with four sub-scores: Structural / RAG / Governance / Operational.
- Strategy scorecard table, metric-level comparison (best value highlighted green), document result table (legacy vs smart chunk counts).

---

## 4. Shared Components

### `ChatMessage.tsx`
Renders a single message bubble. Determines text direction by counting Arabic characters (codepoints `0x0600–0x06FF`); if > 30 % of content is Arabic, `dir="rtl"` is applied. Delegates citation rendering to `SourceCard`.

### `SourceCard.tsx`
Renders an array of `SourceCitation` objects. Document citations are blue; meeting citations are teal. Each card shows: reference ID, page number or timestamp, source type (text / OCR / transcript), speaker label (meetings only), relevance score, and excerpt.

### `LanguageSwitcher.tsx`
Two buttons — **English** and **العربية** — that call `i18n.changeLanguage()`. The active language gets a dark background. Persists selection to `localStorage` and updates `document.documentElement.lang` and `.dir` so the entire browser document reflects the direction.

---

## 5. Bilingual English–Arabic Support

### Architecture

| Layer | Mechanism |
|---|---|
| Translation strings | `i18next` + `react-i18next`; locale files at `i18n/locales/en.json` and `ar.json` |
| Persistence | `localStorage` key `enterprise_ai_language` |
| Document direction | `i18n.on('languageChanged')` sets `document.documentElement.dir = 'rtl'` for Arabic |
| Font loading | Google Fonts: IBM Plex Sans Arabic (400–700); `index.css` uses `:lang(ar)` selector to prioritise the Arabic font stack |
| Textarea direction | `Chat.tsx` inspects each keystroke and sets `dir="rtl"` on the input when Arabic content exceeds 30 % of characters |
| Content direction | `brief_summary` in ELibrary and translated text both receive `dir="rtl"` when the content language is Arabic |
| Tailwind RTL | `rtl:` variant used for layout mirroring (e.g., drawer positioning, flex direction) |

### Translation coverage
Both locale files have matching keys covering all UI text in: navigation, chat interface, e-library, meetings, performance dashboard, and common labels (loading, documents, tokens, energy, etc.). The translation helper `t()` from `react-i18next` is used throughout every page component.

### Server-side translation
The `POST /api/documents/translate` endpoint accepts a `text` string and a `target` language (`'arabic'` or `'english'`) and returns translated text. The ELibrary page caches the result after the first call to avoid repeated round-trips.

---

## 6. RBAC Implementation

### Authentication
- `POST /api/auth/login` returns `access_token`, `username`, `role`, `department`, `is_superuser`.
- Token stored in `localStorage`; sent as `Authorization: Bearer <token>` on every API call via `authHeaders()` in `api/client.ts`.
- On `App` mount, presence of `auth_token` in `localStorage` determines whether `Login` or the main layout is rendered.
- Logout clears all five `localStorage` keys and resets React state.

### Roles
Five roles are in use: `executive`, `compliance`, `analyst`, `it_admin`, `general`.

### Client-side enforcement
The `ROLE_ALLOWED_LEVELS` map in `ELibrary.tsx` lists the sensitivity levels each role may view:

```typescript
const ROLE_ALLOWED_LEVELS: Record<string, string[]> = {
  executive:  ['public', 'internal', 'confidential', 'restricted'],
  compliance: ['public', 'internal', 'confidential'],
  analyst:    ['public', 'internal', 'confidential'],
  it_admin:   ['public', 'internal', 'confidential'],
  general:    ['public', 'internal'],
}
```

When the active `filterSens` value falls outside the user's allowed levels, the document grid is replaced with a lock icon and a descriptive message. This prevents accidental display of restricted data while the server request is in flight.

### Server-side enforcement
The `role` value from `localStorage` is forwarded to every query:
- `POST /api/query/` and `/api/query/stream` include `role` in the request body.
- `GET /api/documents/` accepts `sensitivity_level` and `doc_type` query parameters; the server applies `user_effective_doc_ids` RBAC view.

The dual enforcement (client filters + server RBAC) ensures that even if client-side checks are bypassed the server refuses to return documents the role cannot access.

### Sensitivity level visual cues
| Level | Icon | Colour |
|---|---|---|
| public | 🌐 | green |
| internal | 🏢 | gray |
| confidential | 🔒 | yellow |
| restricted | 🔴 | red |

---

## 7. API Integration Summary

All calls go through `api/client.ts`. The base URL is an empty string (proxied by Vite to `localhost:8000`).

| Page | Key endpoints used |
|---|---|
| Login | `POST /api/auth/login` |
| Chat | `POST /api/query/stream`, `GET /api/models/` |
| ELibrary | `GET /api/documents/`, `POST /api/documents/translate`, `GET /api/documents/{id}/duplicates`, `GET /api/compliance/retention/documents`, `GET /api/compliance/retention/policies` |
| MeetingIntelligence | `GET /api/metrics/meeting-intelligence/runs` |
| ModelPerformance | Classification, Promptfoo, Meeting Intelligence, ESG, and Chunking metric endpoints under `/api/evals/` and `/api/metrics/` |

---

## 8. State Management

The application uses local React `useState` only — no global state library. Cross-component data (auth token, role, username) lives in `localStorage` and is read back on mount. Each page is self-contained and fetches its own data on mount via `useEffect`.

The main shared state held in `App.tsx`:
- `isAuthenticated` (boolean)
- `username`, `role` (strings read from localStorage)
- `activeView` (enum: `'chat' | 'elibrary' | 'meetings' | 'performance'`)

---

## 9. Styling Conventions

- **Tailwind CSS** utility classes throughout; no separate CSS modules.
- **IBM Plex Sans Arabic** loaded from Google Fonts; `:lang(ar)` CSS selector re-orders font fallback stack.
- Custom scrollbar: 6 px width, gray thumb, `border-radius: 3px`.
- Consistent colour coding for doc types (purple = policy, blue = report, amber = contract, etc.) and sensitivity levels repeated across cards, badges, and drawers.
- Sidebar navigation uses emoji as icon placeholders (💬 Chat, 📚 E-Library, ◉ Meetings, ▦ Performance).
