# Phase 10 frontend API dependencies

Status: current client snapshot before Codex's updated OpenAPI handoff.

The private customer workspace must use authenticated, workspace-scoped saved
results. The public `/research` demo is aggregate-only and is never a source for
private customer data. Component fixtures are test-only; production screens do
not fall back to fixture values.

| Frontend area | Current API dependency | Current boundary |
| --- | --- | --- |
| Account and workspace | Generated platform auth, session, workspace and security hooks in `@workspace/api-client-react` | Authentication and workspace changes use server state; cache is cleared when the account/workspace scope changes. |
| File staging and history | Generated upload, job, dataset and result hooks | The UI stages CSV/XLSX files and lists server-returned records; it does not infer analysis results from uploaded files. |
| Analysis workflow | Authenticated requests under `/api/platform/phase10/ingestions` for creation, profiling, mapping, assessment, decision, reassessment, preparation, run status, and progress events | The current hosted run submits descriptive statistics and segmentation only. Dedicated Phase 10 cancellation UX and the broader module workflow await Codex's canonical handoff. |
| Saved result list/detail | `useListPhase10Results`, `useGetPhase10Result` | Displays persisted result summaries, status, cutoff and module availability. |
| Saved analytical sections | `useGetPhase10Section(resultId, module)` | Statistics and segmentation are currently supported. Other section views remain unavailable unless that module is present in the selected saved result and its endpoint returns persisted data. |
| Customer-level lookup | `useGetPhase10CustomerResults(resultId)` | Customer IDs are supplied by the signed-in user; requests are bounded to 200 IDs and pagination is explicit. The server remains the authorization boundary. |
| Reporting and downloads | No Phase 10 report-generation hook is present in this client snapshot | Do not create client-side reports from synthetic or public research data. Integrate after Codex supplies the canonical endpoint and schema. |

## Codex handoff

Codex owns `lib/api-spec/openapi.yaml` and backend API implementation. When the
reviewed handoff is available, regenerate the React client from that canonical
specification, then update this register with the exact generated operations,
request/response types, supported modules, cancellation and report-download
flows. Do not invent fields or edit the OpenAPI contract independently.

## Runtime verification boundary

Private App Storage passed a synthetic write/read/delete test across separate
processes. This verifies the configured development bucket path only; it does
not verify production deployment access. The Replit development database has no
application or worker roles or initialized tables, and production database
roles and deployment are not verified. Keep operator and migration credentials
out of ordinary web and worker processes.
