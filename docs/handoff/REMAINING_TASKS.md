# Remaining work — Codex owns execution

Implementation checkpoint: frontend `9e3529c`; approved backend `ebab815`.
This is an inventory, not authorization to merge, publish, buy services, retrain
models or implement Phase 11, ZIP upload or Guest Mode.

## P0 — Mandatory functionality and release blockers

| ID / order | Status, exact problem and code | Dependencies / complexity | Approach and objective acceptance |
|---|---|---|---|
| P0-01 / 1 | PARTIAL: separate frontend/backend histories; old temporary branches are not final combined builds | None / M | Fetch all preserved branches; construct controlled combined revision from latest main with both reviewed ancestors and latest frontend. Retain approved backend `api/platform`, migrations and scientific engine. Resolve generated-client collisions. Record SHA, clean diff, no lost source; never overwrite official branch with experimental tree. |
| P0-02 / 2 | BLOCKED_BY_INFRASTRUCTURE: no verified isolated administrative execution scope or secure connection installed | Owner-authorized admin host / M | Use separate authorized environment if project-level secrets cannot establish isolation. Obtain connection solely through secure admin input. No admin URL in ordinary web/worker. Read-only connection/TLS/identity/authority diagnostics must succeed with sanitized output. Password rotation remains mandatory before release. |
| P0-03 / 3 | PARTIAL: `provisioning.target_name()` rejects postgres; runtime bundle creation assumes URL username equals SQL role | P0-02 / L | Codex adapts approved `provisioning.py`/`runtime_config.py` for explicit Supabase target authorization and ROLE.PROJECT_REF transport identity, retaining actual role verification. Test exact target pinning, TLS and cross-project denial; do not simply remove guards or touch managed schemas/roles. Inspect credential logging and default grants first. |
| P0-04 / 4 | BLOCKED_BY_INFRASTRUCTURE: roles/migrations/keys absent for Supabase | P0-03 / L | Execute approved runbook once compatible, separate restricted app/worker/migration/operator bundles. Required head a1106b507d01, 29 forced-RLS tables, five role policies. Verify each restricted login and deny anon/authenticated/Data API exposure. Repeat initialization safely without password rotation. |
| P0-05 / 5 | PARTIAL: governed upload→predict workflow only component-tested; `Phase10WorkflowPage` and helpers | P0-01, isolated DB first / L | Reuse implemented controls. Exercise CSV/XLSX/multi-source roles, grain/money/coverage, reassess/decision/prepare, model/evidence/outputs, exact dependency acknowledgment, progress/cancel/result. Requests must match approved capabilities and persist across restart. |
| P0-06 / 6 | BLOCKED_BY_SCIENTIFIC_EVIDENCE: TEST and predictive release require verified lineage/historical exposure | Dataset/evidence authority / L | Use approved source-review/operator mechanisms, not UI overrides. Genuine independent TEST requires explicit authorization and complete historical inventory. Verify abstention without prerequisites; never consume historical TEST again or invent release evidence. |
| P0-07 / 7 | PARTIAL: customer/forecast continuations and report calls not live-certified; CustomerDashboard | P0-05 / M | Test signed tokens with invariant filters across empty/sparse pages; all customer section_delivery fields; multiple currencies/horizons, account/workspace reset. Download real PDF/XLSX/CSV, inspect content and authorization; enforce both resource-limit diagnostics. Existing component tests are evidence, not replacement acceptance. |
| P0-08 / 8 | PARTIAL: campaign exposure selector/reference absent; richer constraints/accounting incomplete | P0-05, released strategy evidence / M | Reuse RetentionExportPanel; implement explicit reference for exposure, segment/operational constraints and probability-gain assumptions where supported. Test all five strategies. Timing-only accepts independent budget currency; financial paths enforce exact money prerequisites. |
| P0-09 / 9 | BLOCKED_BY_INFRASTRUCTURE: production worker/readiness/storage/operator/maintenance unverified | P0-04 / L | Scoped web/worker launchers, genuine synthetic analytical job, durable restart recovery, authorized reports and storage, source review and scheduled reconciliation. Never use dev DB as proof of production. No publication without owner authorization. |
| P0-10 / 10 | PARTIAL: no latest combined acceptance or exact-head CI | All preceding / L | Full Python/conformance, React/typecheck/build, authenticated multi-user browser, synthetic timing+money workflows, abstention, cancel/restart, export and integrity. Report exact SHA/counts, no skipped mandatory conformance; ensure all CI checks on latest PR heads. |

## P1 — Important corrections and usability

| ID / order | Status and files | Dependencies / complexity | Approach / acceptance |
|---|---|---|---|
| P1-01 / alongside P0-05 | PARTIAL workspace rename in HostedApp.Settings uses active ID after row edit | None / S | Retain selected edit ID; clicking inactive row must rename that row only. Regression with two workspaces. |
| P1-02 / after persisted fixtures | PARTIAL 19-section domain presentation, BusinessSectionsPanel/CustomerDashboard | Approved real payloads / L | Use section matrix in primary handoff. Reuse charts from historical pages but never historical/private data interchangeably. Curated generic fields are not finished visualizations. Every module needs actual support/units/denominator/abstention labels. |
| P1-03 / after P0-07 | PARTIAL customer-specific intelligence visuals | Real profile fixtures / M | Replace remaining generic response fields with dedicated timing, amount, reliability and trajectory views without hiding completion metadata. |
| P1-04 / final acceptance | IMPLEMENTED_NOT_VERIFIED responsive/accessibility behavior | Completed domain UI / M | Desktop/phone keyboard, labels, axe, overflow and readable charts; no authentication bypass for screenshots. |
| P1-05 / after combined build | PARTIAL stale status/API dependency docs | P0-01 / S | Primary handoff supersedes older descriptive-only claims. Update old status after real verification; retain old result provenance, never relabel old counts as new. |
| P1-06 / after P0-01 | PARTIAL wrapper/generated client overlap | Contract reconciliation / M | Review phase10.ts/index exports, regenerate from final canonical spec using normalization scripts. Confirm all 25 operations and consumer typechecks. |

## P2 — Optional, not immediate authorization

| ID | Status / scope | Dependency / complexity | Acceptance |
|---|---|---|---|
| P2-01 | NOT_IMPLEMENTED alternate private-storage adapter | Hosting decision / M | Only if requested: implement upload/download/delete interface and security/restart/integrity tests; current code supports Replit only. |
| P2-02 | Optional Vitest environment startup tuning | Stable tests / S | Reduce jsdom startup cost while retaining file isolation and identical results. |

Do not restart completed authentication, workspace, ingestion controls or historical
research. Preserve all protected assets and approved scientific safeguards.
