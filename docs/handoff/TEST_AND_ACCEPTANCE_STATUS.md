# Test and acceptance status

## Provenance

Latest frontend implementation is `9e3529c` (same tested source tree as `1db8d6a`
plus final timing-only test assertions). No new extensive acceptance cycle was
started for this handoff. Green results from separate branches are **not** a
successful final combined application test.

| Evidence | Revision/environment/result |
|---|---|
| React latest | `9e3529c` source tree, local Node24/pnpm10: `pnpm --filter @workspace/oelp-customer-intelligence test`: **58 passed, 6 files**. Tests use mocked APIs. |
| Latest artifact typecheck | Same working tree: `pnpm --filter @workspace/oelp-customer-intelligence typecheck`: passed. |
| Latest production build | Same working tree: `pnpm --filter @workspace/oelp-customer-intelligence build`: passed. |
| Older frontend Python | Reviewed `395d624` evidence: **350 passed, 2 expected skips** (ignored research backups absent from Git). Not rerun for latest frontend. |
| Older PostgreSQL conformance | Reviewed checkpoint: **18 passed**, isolated PostgreSQL17/restricted roles/real adapter. Not latest combined acceptance. |
| Older React | Reviewed checkpoint: **50 passed, 5 files**, superseded locally by 58/6. |
| Older browser | Five consecutive account/workspace acceptance passes, reviewed checkpoint; not complete upload-to-prediction acceptance. |
| Reviewed frontend CI | https://github.com/Punit-IITPKD/OELP_project/actions/runs/46301069581 — historical, not final handoff CI. |
| Approved backend CI | Supplied checkpoint evidence: **374 Python**, **18 conformance**; https://github.com/Punit-IITPKD/OELP_project/actions/runs/46305995824 . Verify associated head in GitHub; not combined/frontend acceptance. |
| Latest remote CI | Not verified during handoff. Pushing triggers applicable PR checks; Codex must inspect exact final commit. |

Latest build: entry 335.74 kB / 100.14 kB gzip; CustomerDashboard lazy route
88.89 kB / 22.40 kB gzip; workflow lazy route 63.11 kB / 16.40 kB gzip.
Build emitted no warnings. Vitest noted six jsdom environment startups; not a
failure. Previous Python warning: Starlette/httpx deprecation (not rerun).

## Verification matrix

“Not executed” below means no latest approved-combined or production acceptance;
it does not erase older tests listed above.

| Category | Current evidence / final required execution |
|---|---|
| Python regression / PostgreSQL conformance | Older branch results above; rerun complete suite with real adapter on combined SHA. |
| React / typecheck / build | Latest local passed 58/6; commands above, component environment only. |
| Authentication/workspace browser | Older five passes; rerun e2e-platform account-workspace.spec.ts on combined. |
| Desktop/mobile/accessibility | Keyboard navigation component tests; full latest desktop/phone/axe not executed. |
| Account/workspace isolation | Cache reset/component and older foundation coverage; latest two-user browser not executed. |
| Upload→analysis | Earlier synthetic descriptive/segmentation backend fixture; complete latest upload-to-result browser not executed. |
| Predictive / timing-only / monetary execution | UI request/strategy component coverage only; genuine latest jobs not executed. |
| Scientific abstention / independent TEST | Engine safeguards exist; new production evidence/authorization not available. Not executed live. |
| Multi-horizon output | Saved-scope request controls tested; genuine multiple-horizon persisted delivery not executed. |
| Customer continuation | Focused regression for section tokens and empty advancing forecast pages; live sparse pages, signed token expiry and completion metadata not executed. |
| Retention | Timing-only no-money request with independent budget currency mocked; financial controls component-tested. All five strategies live not executed; exposure UI incomplete. |
| Saved comparison | Mocked saved-run comparison tested; latest genuine persisted comparison not executed. |
| Descriptive drift / predictive drift / frozen monitoring | Not executed end to end; treat separately. |
| PDF / XLSX / CSV | Server calls and bounded filters wired; structured report limit errors mocked. No latest genuine files downloaded/inspected. |
| Cancellation | Existing API/UI wiring; latest running-job cancellation/recovery not executed. |
| Worker/app restart | Earlier job persistence tests only; final combined service restart acceptance not executed. |
| Storage | Earlier real development synthetic cross-process round-trip; production and worker/restart acceptance not executed. |
| Operator / maintenance | Approved backend implementation; not provisioned or run in production. |
| Research separation | Existing routing/component evidence; latest signed-in browser separation not executed. |

No sign-in bypass was added. Signed-in final dashboard UI was not visually
verified. No claim of live Supabase connectivity, role grants, migrations or TLS.

## Reproduce safely

Use locked Python3.11 (`requirements-ci.txt`), not ambient mismatched packages:

```sh
uv run --no-project --python 3.11 --with-requirements requirements-ci.txt \
  python -m pytest
pnpm --filter @workspace/oelp-customer-intelligence test
pnpm --filter @workspace/oelp-customer-intelligence typecheck
pnpm --filter @workspace/oelp-customer-intelligence build
pnpm --filter @workspace/api-spec run codegen
```

For integration tests follow `.github/workflows/tests.yml` exactly: isolated
PostgreSQL17 database named `oelp_platform_test`, test-only migration superuser,
restricted app/worker/operator logins, `PLATFORM_TEST_DATABASE=1`,
`PHASE104_ADAPTER_FACTORY=api.platform.phase10_adapter`, synthetic SESSION_SECRET
and analytical V1 signing key with current version v1, `OELP_HOSTED_MODE=0`.
Install dependencies before commands; do not paste real credentials into commands.
`python scripts/bootstrap_platform_test_db.py` is **DISPOSABLE-TEST-ONLY**.
Never run it on Supabase production/shared DB. Linux Nix needs a writable explicit
Unix-socket directory; run postgres as a tracked persistent process during tests.
No Docker is needed in Replit; CI's PostgreSQL service is GitHub-specific.

Conformance: reproduce the dedicated job in tests.yml with the real adapter;
require 18 actual cases and no mandatory skips rather than accepting collection
or exit status alone. Browser dependencies:

```sh
pnpm --filter @workspace/oelp-customer-intelligence exec playwright install --with-deps chromium
pnpm --filter @workspace/oelp-customer-intelligence test:e2e:platform
```

`playwright.platform.config.ts` uses e2e-platform/, Chromium, one worker, no retries,
1366×768, OELP_BASE_URL default 127.0.0.1:5010, managed hosted script; configure
matching PORT and test-only database roles. Traces/video/screenshots are disabled
to avoid credential leakage. Research browser tests use playwright.config.ts and
test:e2e. Never publish authenticated traces or synthetic secrets as real secrets.

## Research integrity — freshly rechecked at handoff

`python3.11 scripts/qa_artifact_integrity.py verify docs/qa/artifact-integrity-baseline.json`
passed: **67 canonical artifacts** match baseline
`a4aaaaa22e2e629d8bb5d8d2c48cb5acdab945a1`.
All **127 protected files** hash to their recorded Git blobs in
`docs/phase10/preservation.json`, baseline
`59619e86b944d86c01b6f617b6d972e3f9f79ed7`; zero changed/missing paths.
Reproduce inventory assertions using `tests/phase10/test_preservation.py`.
No models retrained, forecasts regenerated or conclusions altered.

Eleven principal notebooks remain under notebooks/: 01 EDA; 02 feature
engineering; 03 interpurchase distributions; 04 KMeans; 05 statistical/temporal
validation; 06 Purchase Clock; 07 spending/revenue; 08 behavior; 09 reliability/
explainability; 10 revenue risk/retention; 11 trajectory analysis. Additional
pandas_profinling.ipynb is not a twelfth principal research milestone.
Historical TEST exposure remains protected by backend lineage/holdout safeguards;
integrity hashes do not prove newly authorized predictive release.

## Performance provenance and limitations

Prior status records at the reviewed frontend checkpoint report locked Python
3.11.14, four CPUs, 3 fresh cold trials, 20 warm endpoint samples:
summary cold median 261.6 ms, customer detail 230.3 ms; warm 9.2/10.8 ms;
start-to-health 5,433 ms. Earlier pre-snapshot 4,261.8/4,292.6 ms.
Historical home static JS graph: 350,140 bytes / 105,531 gzip versus unsplit
889,810 / 240,940. These are historical saved trajectory serving and route-splitting
measurements, **not** new governed analysis job latency or latest combined runtime.
Evidence summary is `docs/phase10/REPLIT_IMPLEMENTATION_STATUS.md`; locate existing
trajectory benchmark/QA scripts and serving snapshots before reproducing. Raw
timing observations were not recaptured during handoff; do not invent stronger
commit-level/raw-sample provenance than that historical record supplies.

Release gates: exact combined-head CI, live restricted-role/TLS/RLS checks,
synthetic end-to-end analysis/reporting/isolation/restart, private storage and
maintenance acceptance, credential rotation and production security review,
owner approval before publication. Leave PR13/14 unmerged.
