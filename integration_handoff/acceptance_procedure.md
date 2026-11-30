# Authenticated Replit acceptance

Use the existing owner account, current session, and a separate workspace per synthetic dataset. Check the CSV bytes against [the dataset manifest](dataset_manifest.json) before sending any file. These expectations come from the verified disposable execution. Record actual Replit responses separately.

## Session and workspace

For platform login, use GET /api/platform/auth/csrf (200), then POST /api/platform/auth/login (200) with username and password JSON and the pre-session CSRF token. Preserve session cookies. For hosted authentication, obtain the deployment's existing authorized session. GET /api/platform/auth/session (200) reports active_workspace_id, workspace_role and current csrf_token. Select the target with POST /api/platform/workspaces/{workspace_id}/select (200, no body) if needed. Refresh the session after selection. All POSTs below use the session cookie, same-origin Origin, and current X-CSRF-Token. Use JSON for POST bodies except for upload.

## Request sequence

1. **Upload.** POST /api/platform/phase10/standardized-upload (202) with multipart file containing the unchanged CSV and metadata containing the matching [JSON object](metadata/) as text. Keep upload_id, workspace_id, workflow_id and job_id. Example with an existing local cookie jar and current token:

   ~~~bash
   curl --fail-with-body -b "$COOKIE_JAR" -H "Origin: $BASE" \
     -H "X-CSRF-Token: $CSRF" -F "file=@$CSV;type=text/csv" \
     --form-string "metadata=$(cat "$METADATA_JSON")" \
     "$BASE/api/platform/phase10/standardized-upload"
   ~~~

   Inspect validation.accepted_rows, rejected_rows, quarantined_rows, duplicate_rows_removed and warnings. Compare capabilities[].status, reason_code and missing_requirements. A has monetary data. B and C should carry the missingpurchasemoney warning and RF fallback. Predictive and cohort execution requires separate trusted source closure. Upload semantic validation can return 422 and an oversized file can return 413.
2. **Poll.** GET /api/platform/jobs/{job_id} (200) until succeeded. queued and running are intermediate. For failed or cancelled, record status and error_code and inspect the worker. GET /api/platform/phase10/ingestions/{workflow_id} (200) should then return status completed and the persisted result_id. Use that result_id for the following steps.
3. **Read the saved summary.** GET /api/platform/phase10/results/{result_id} (200). Inspect sections, availability, cutoff and dataset version. Compare delivered outputs to the manifest.
4. **Read sections.** GET /api/platform/phase10/results/{result_id}/sections/statistics and /sections/segmentation (200 as workspace owner). Compare actual KPI values. Check /sections/behavior, /sections/trajectories, /sections/functional and /sections/lifecycle when the saved summary indicates delivery. An unavailable section can return 404 and a section outside the approved request can return 409.
5. **List customers.** POST /api/platform/phase10/results/{result_id}/customer-directory with {"limit":2} (200). Read rows and use the returned opaque continuation to request another page with the same filters. Keep a customer_id from a returned row.
6. **Read the profile.** GET /api/platform/phase10/results/{result_id}/customers/{customer_id} (200). Match customer_id and directory.customer_id to the selected row, and check section_delivery. An unknown or unauthorized customer returns 404.
7. **Create a report.** As result owner, POST /api/platform/phase10/results/{result_id}/exports with {"format":"pdf","sections":["statistics"],"detail":"aggregate"} (201). Keep export_id, bytes and download_path. An unapproved section returns 409 UNAUTHORIZED_OUTPUT. An out-of-scope requested horizon returns 409 UNRELEASED_HORIZON. A nonowner receives 403 on publication.
8. **Download.** GET the returned download_path using the same session (200). Check attachment disposition, private/no-store caching, application/pdf, file length matching bytes, and PDF signature. Open the file and verify its statistics. A missing, out-of-scope, or nonowner report can return 404.
9. **Governed run.** Use Dataset C's staged upload in the manual workflow in [certification and execution](predictive/certification_and_execution.md). Verify actual lineage inventory and source correspondence, certify the four reviewed closure records and the 4-day derived horizon, and obtain explicit TEST approval. POST /api/platform/phase10/ingestions/{workflow_id}/run (202), then poll as in step 2. Reopen the signed summary and /sections/forecasts. Compare availability counts against [the source evidence](predictive/source_evidence.json). A stale revision, incompatible certificate or missing dependency acknowledgement can block submission. The 4-day window abstention is a saved release result.
10. **Verify persistence and isolation.** Open a fresh authorized session, select the original workspace and reopen the same saved result, a section and the same authorized report (200). Then select a different workspace where the same test account is also owner and repeat the original result, section, directory, profile and report requests (404 for the inaccessible result). Send the current CSRF token on the directory POST so the test exercises scope. Repeat a read with no authenticated session and expect 401 under platform API authentication. A workspace member lacking owner access can receive 403 on whole-section and publication requests.

Treat HTTP 503 as a service or integrity failure. Check database, worker readiness, private storage, signing-key compatibility and sanitized server exceptions before declaring acceptance.
