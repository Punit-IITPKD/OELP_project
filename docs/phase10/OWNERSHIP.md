# Phase 10 ownership

| Owner | Paths and decision rights |
| --- | --- |
| Codex | `src/phase10/`, `tests/phase10/`, and architecture, audit, scientific safeguards, versioning, schemas, catalog and fixtures in `docs/phase10/`. Maintains typed analytical interfaces, invariant checks and preservation evidence. |
| Replit | `artifacts/`, `app/`, `api/`, `lib/`, Replit configuration and web launcher, and future consumer-side integration and tests. Owns UI, infrastructure, hosting, transport, authentication and client generation. Changes to these paths require an explicitly approved integration task. |
| Central project manager | Review Proposed Changes chat. Reviews science and release criteria, cross-team contract changes, compatibility and the transition beyond 10.0. |
| Historical research | Baseline notebooks, datasets, scripts, trained models and research outputs are protected. Reuse later through reviewed adapters with task-appropriate scientific evidence. |

The authoritative shared wire source is `docs/phase10/contracts/phase10.schema.json` with the versioned module catalog. Pydantic types and the exporter keep the checked-in document synchronized. Consumers must derive from the published schema rather than independently redefining semantics. Cross-team changes require managerial review followed by a versioned contract publication and consumer agreement.
