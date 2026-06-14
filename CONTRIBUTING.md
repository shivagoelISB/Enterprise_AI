# Contributing to Enterprise AI Platform

This guide covers everything you need to contribute effectively: branch conventions, commit style, the PR process, running tests locally, and code style rules.

---

## Table of Contents

1. [Branch Naming Conventions](#branch-naming-conventions)
2. [Commit Message Format](#commit-message-format)
3. [Pull Request Process](#pull-request-process)
4. [Running Tests Locally](#running-tests-locally)
5. [Code Style](#code-style)
6. [Branch Protection Rules](#branch-protection-rules)
7. [Adding New Components](#adding-new-components)

---

## Branch Naming Conventions

All branches must be cut from `develop`.

| Prefix | Purpose | Example |
|---|---|---|
| `feature/` | New functionality | `feature/rag-chunking-strategy` |
| `fix/` | Bug fix | `fix/auth-token-expiry` |
| `doc/` | Documentation only | `doc/update-agent-tool-guide` |
| `infra/` | Infrastructure, CI, tooling, deps | `infra/bump-langchain-0.2.2` |

Rules:
- Use **lowercase and hyphens only** — no spaces, underscores, or special characters.
- Keep the description short and specific (3–5 words).
- The CI `pr-checks.yml` workflow will reject PRs from branches that do not match this pattern.

---

## Commit Message Format

This project follows [Conventional Commits](https://www.conventionalcommits.org/).

```
<type>(<scope>): <short description>

[optional body — explain WHY, not WHAT]

[optional footer — e.g. Closes #42]
```

### Types

| Type | When to use |
|---|---|
| `feat` | A new feature |
| `fix` | A bug fix |
| `docs` | Documentation changes only |
| `style` | Formatting (no logic change) |
| `refactor` | Code restructuring without behaviour change |
| `perf` | Performance improvement |
| `test` | Adding or fixing tests |
| `ci` | CI/CD workflow changes, deps, tooling |

### Scopes (use the architectural layer from `CLAUDE.md`)

`api`, `agents`, `rag`, `llm`, `multimodal`, `data`, `observability`, `auth`, `worker`, `infra`

### Examples

```
feat(rag): add sentence-window chunking strategy

fix(api): handle None body in multimodal upload endpoint
Closes #87

ci(deps): bump pymilvus from 2.4.3 to 2.4.5

test(agents): add unit tests for tool registry deregistration
```

---

## Pull Request Process

### Standard Flow — feature/* or fix/* → develop

```
1.  git checkout develop && git pull origin develop
2.  git checkout -b feature/<your-description>
3.  ... make changes, commit using Conventional Commits ...
4.  git push -u origin feature/<your-description>
5.  Open a PR targeting develop on GitHub
6.  Fill in the PR template completely (empty descriptions are rejected by CI)
7.  All CI checks must go green: Lint → Unit Tests → Docker Build
8.  All PR checks must pass: branch naming, description present
9.  Request review from at least one team member
10. Address review comments with additional commits
11. Reviewer approves and squash-merges the PR
12. Delete the feature branch after merge
```

### Promoting develop → main (release)

```
1.  Ensure all planned features are merged into develop and CI is green
2.  Open a PR from develop → main titled: release: vX.Y.Z
3.  Two approving reviews required
4.  All CI checks must pass
5.  Squash-merge into main
6.  Tag the merge commit:
      git tag -a vX.Y.Z -m "Release vX.Y.Z"
      git push origin vX.Y.Z
```

### Emergency Fix Flow

For urgent production fixes:

```
1.  git checkout develop && git pull origin develop
2.  git checkout -b fix/<description>
3.  Make the minimal fix, commit with: fix(<scope>): <description>
4.  Open a PR targeting develop — request expedited review
5.  After merge to develop, immediately open a release PR: develop → main
```

---

## Running Tests Locally

### Setup

```bash
# Create a virtual environment with Python 3.11
python3.11 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate

# Install dev dependencies (excludes heavy ML packages like torch, speechbrain)
pip install -r requirements.dev.txt
```

### Unit Tests (no Docker required)

```bash
# Run all unit tests with a coverage summary
pytest tests/unit/ --cov=src --cov-report=term-missing -q

# Run a specific test file
pytest tests/unit/test_rag_pipeline.py -v

# Run tests matching a keyword
pytest tests/unit/ -k "chunking" -v
```

### Integration Tests (requires running Docker services)

```bash
# Start the dev stack
make dev-up

# Wait for services to become healthy, then run
pytest tests/integration/ -v

make dev-down
```

### End-to-End Tests

```bash
make dev-up
pytest tests/e2e/ -v
make dev-down
```

### HTML Coverage Report

```bash
pytest tests/unit/ --cov=src --cov-report=html -q
# macOS
open htmlcov/index.html
# Windows
start htmlcov/index.html
```

---

## Code Style

### Linter and Formatter: ruff

`ruff` is the project's unified linter and formatter. It replaces `flake8`, `isort`, `pyupgrade`, and `black`. Configuration lives in `pyproject.toml`.

```bash
# Install (already in requirements.dev.txt)
pip install ruff==0.4.4

# Check for lint errors
ruff check src/ tests/

# Auto-fix fixable issues
ruff check --fix src/ tests/

# Format code
ruff format src/ tests/

# Check formatting without modifying (what CI runs)
ruff format --check src/ tests/
```

### General Style Rules

- **Type annotations** — annotate all function signatures using Python 3.11 syntax (`X | Y` union, not `Optional[X]`).
- **Pydantic** — use `model_config = ConfigDict(...)` (V2 style — no `class Config`).
- **Logging** — use `structlog` exclusively. Never use `print()` or the standard `logging` module directly.
- **Observability** — all new services must emit OpenTelemetry spans via `src/observability/tracing/`.
- **Data access** — all database/cache/vector-store access must go through the adapter interfaces in `src/data/`. No direct DB calls from route handlers.

---

## Branch Protection Rules

The following rules are enforced on the GitHub repository. They cannot be bypassed (including by admins on `main`).

### `main`

| Setting | Value |
|---|---|
| Direct pushes | Blocked |
| Required approving reviews | **2** |
| Dismiss stale approvals on new commits | Enabled |
| Required status checks | `Lint (ruff)`, `Unit Tests (pytest)`, `Docker Build`, `Enforce Branch Naming`, `Require PR Description` |
| Branches must be up to date | Enabled |
| Linear history (squash/rebase only) | Enforced |
| Force push | Disabled |
| Deletion | Disabled |
| Applies to admins | Yes |

### `develop`

| Setting | Value |
|---|---|
| Direct pushes | Blocked |
| Required approving reviews | **1** |
| Required status checks | Same as `main` |
| Linear history | Enforced |
| Force push | Disabled |
| Deletion | Disabled |

### One-time setup (run by a repo admin)

```bash
# Apply branch protection to main
gh api repos/{owner}/{repo}/branches/main/protection \
  --method PUT \
  --field required_status_checks='{"strict":true,"contexts":["Lint (ruff)","Unit Tests (pytest)","Docker Build","Enforce Branch Naming","Require PR Description"]}' \
  --field enforce_admins=true \
  --field required_pull_request_reviews='{"required_approving_review_count":2,"dismiss_stale_reviews":true}' \
  --field restrictions=null \
  --field required_linear_history=true \
  --field allow_force_pushes=false \
  --field allow_deletions=false

# Apply branch protection to develop
gh api repos/{owner}/{repo}/branches/develop/protection \
  --method PUT \
  --field required_status_checks='{"strict":true,"contexts":["Lint (ruff)","Unit Tests (pytest)","Docker Build","Enforce Branch Naming","Require PR Description"]}' \
  --field enforce_admins=false \
  --field required_pull_request_reviews='{"required_approving_review_count":1,"dismiss_stale_reviews":true}' \
  --field restrictions=null \
  --field required_linear_history=true \
  --field allow_force_pushes=false \
  --field allow_deletions=false

# Create PR labels
gh label create feature       --color 0075ca --description "New functionality"
gh label create bug            --color d73a4a --description "Bug fix"
gh label create documentation  --color 0052cc --description "Documentation only"
gh label create infrastructure --color bfd4f2 --description "Infrastructure / CI / tooling"
```

---

## Adding New Components

When adding a new service, agent tool, or data adapter, ensure compliance with the architectural constraints in `CLAUDE.md`:

1. **Agent tools** — register through the central tool registry in `src/agents/tools/`.
2. **Data access** — implement through the adapter interfaces in `src/data/`. Do not call external services directly from route handlers.
3. **Observability** — every new service must integrate with:
   - `src/observability/tracing/` (OpenTelemetry spans)
   - `src/observability/logging/` (structlog)
   - `src/observability/metrics/` (Prometheus counters/histograms where appropriate)
4. **Dependencies** — add production packages to `requirements.txt`; add test/lint-only packages to `requirements.dev.txt`. Heavy ML packages (torch, speechbrain, opencv) belong in `requirements.txt` only.
5. **Tests** — unit tests for all new business logic in `tests/unit/`; integration tests for any new external service adapter in `tests/integration/`.
