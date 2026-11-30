# C-007 API contract

The verified backend is commit `777777186cf4c29868ee438876a6c3118df03833`. [Pinned OpenAPI operations](https://github.com/Punit-IITPKD/OELP_project/blob/777777186cf4c29868ee438876a6c3118df03833/lib/api-spec/openapi.yaml) and [saved section projection](https://github.com/Punit-IITPKD/OELP_project/blob/777777186cf4c29868ee438876a6c3118df03833/lib/api-spec/openapi.yaml#L6585) define the contract.

## Endpoints

All paths below include the /api prefix. Use the existing session and selected workspace. POST requests require the existing same-origin and CSRF headers. [Acceptance procedure](acceptance_procedure.md) gives the request sequence and errors.

| Endpoint | Request and successful response |
|---|---|
| POST /api/platform/phase10/standardized-upload | Multipart file and metadata JSON text. HTTP 202 returns workspace_id, upload_id, workflow_id, dataset_id, job_id, nullable result_id, status, validation and capabilities. |
| GET /api/platform/jobs/{job_id} | HTTP 200 job record. Check status and error_code. |
| GET /api/platform/phase10/ingestions/{workflow_id} | HTTP 200 scoped workflow. Read status and persisted result_id. |
| GET /api/platform/phase10/results/{result_id} | HTTP 200 signed-result summary, including dataset_version, cutoff, sections and availability. |
| GET /api/platform/phase10/results/{result_id}/sections/{section} | HTTP 200 returns the section projection itself. Whole sections require workspace owner access. KPI fields below are optional. |
| POST /api/platform/phase10/results/{result_id}/customer-directory | JSON such as {"limit":2}. HTTP 200 returns rows and nullable continuation, plus page counts. |
| GET /api/platform/phase10/results/{result_id}/customers/{customer_id} | HTTP 200 returns customer_id, nullable directory, sections, section_delivery and forecasts. |
| POST /api/platform/phase10/results/{result_id}/exports | JSON such as {"format":"pdf","sections":["statistics"],"detail":"aggregate"}. HTTP 201 returns export_id, format, bytes and download_path. |
| GET /api/platform/phase10/results/{result_id}/exports/{export_id}/download | HTTP 200 private file attachment. |
| POST /api/platform/phase10/ingestions/{workflow_id}/run | JSON production_request and execution. HTTP 202 returns a scoped job_id and workflow. [Governed body and prerequisites](predictive/certification_and_execution.md). |

The three [metadata](metadata/) files are the exact C-006 objects. Omitted purchase_only and refunds_unsigned default to false for all three. Dataset B omits immediate_availability_confirmed, which defaults to false, and supplies explicit AvailableAt on each row. A and C explicitly confirm immediate availability based on their deterministic fixture semantics. source_timezone and coverage default to null if omitted by another caller. All three demos explicitly supply both. File limit is 20,000,000 bytes.

## Statistics section

Metric-group status is available, partial, or unavailable. A metric group carries status, observation, limitations (string array), and nullable unavailable_reason. Its observation object has nullable UTC start, UTC end_exclusive, nullable numeric coverage fraction, and left_truncation (possible, known, excluded_by_design, or unknown).

| Field | Structure |
|---|---|
| business_kpis | Metric group with integer unique_customers, completed_purchases, single_purchase_customers, repeat_customers; repeat_purchase_rate has nullable numeric value in [0,1], integer numerator and denominator. The denominator is observed eligible buyers. |
| monthly_customer_trends[] | month (YYYY-MM), status, coverage_status, UTC observation_start and observation_end_exclusive, nullable numeric coverage, nullable integer newly_observed_customers, returning_customers, active_customers and completed_purchases, and nullable unavailable_reason. Counts refer to observed purchase history. |
| monetary_kpis.by_currency[] | status, currency, decimal strings gross_purchase_revenue and average_transaction_value, integer monetary_purchase_count and eligible_purchase_count, and monetary_coverage fraction. The parent is a metric group. |
| monetary_kpis.by_currency[].revenue_per_customer | Optional metric-group object. It adds currency, decimal strings gross_purchase_revenue and value, integer eligible_customer_count and active_customer_count, and numeric monetary_coverage. Eligible customers have at least one comparable purchase in the currency. Active customer count includes observed buyers across all currencies. Coverage here is comparable purchases in that currency divided by all eligible purchases. |
| monthly_revenue_trends[] | month and nullable previous_month (YYYY-MM), status and coverage_status, UTC observation_start and observation_end_exclusive, nullable coverage and monetary_coverage fractions, nullable integer eligible_purchase_count and known_monetary_purchase_count, nullable unavailable_reason, and by_currency array. Month-level monetary coverage is known-money purchases across currencies divided by eligible purchases. |
| monthly_revenue_trends[].by_currency[] | Per-currency status and currency, nullable decimal strings gross_purchase_revenue, comparable_previous_month_revenue and absolute_change, nullable integer monetary_purchase_count, nullable numeric growth_percentage, nullable growth_unavailable_reason and unavailable_reason. A currency row is emitted when comparable amounts for it were observed in the current or prior month. |
| customer_revenue_concentration.by_currency[] | Per-currency status and currency, integer eligible_customer_count and top_customer_count, decimal strings top_customer_gross_revenue and total_comparable_gross_revenue, nullable numeric contribution_percentage, numeric monetary_coverage and nullable unavailable_reason. Parent is a metric group. Round up 10% of eligible customers and break revenue ties by ascending canonical customer ID. |
| business_observations[] | String id and statement, string arrays metric_references and limitations. References are JSON Pointers relative to the section response. |

Monthly coverage_status is complete, partial, unknown, or unobserved. Currency growth compares adjacent, fully observed UTC calendar months with complete monetary attribution and a nonzero previous-month revenue. A known zero denominator preserves the comparable prior revenue and absolute change. Unobserved month revenue is unknown. Growth reasons are no_previous_month, current_month_observation_incomplete, previous_month_observation_incomplete, current_month_monetary_coverage_incomplete, previous_month_monetary_coverage_incomplete, and zero_previous_month_revenue.

## Segmentation section

`revenue_contribution` is a metric group. It has nullable currency, gross_revenue_denominator (decimal string), monetary_purchase_count and eligible_purchase_count (integers), and monetary_coverage (fraction). It has integer assigned_customer_count and unassigned_customer_count, numeric assignment_coverage, segments[], and nullable unassigned row. Each row has nullable segment_id, label, integer customer_count, monetary_purchase_count and eligible_purchase_count, nullable numeric monetary_coverage, nullable decimal-string gross_purchase_revenue, and nullable numeric revenue_contribution_percentage. When available, the denominator includes comparable gross revenue from unassigned customers.

`business_observations[]` follows the same shape as in statistics. The highest-contribution observation refers to measured segments.

## Consumer rules

Use `getPhase10Section`, `useGetPhase10Section` and `Phase10SavedSectionProjection` from `@workspace/api-client-react`. Use `schemas.GetPhase10SectionResponse` from `@workspace/api-zod`. Consume the generated artifacts from the pinned revision. [Generated React types](https://github.com/Punit-IITPKD/OELP_project/blob/777777186cf4c29868ee438876a6c3118df03833/lib/api-client-react/src/generated/api.schemas.ts#L3291) Â· [Generated validator](https://github.com/Punit-IITPKD/OELP_project/blob/777777186cf4c29868ee438876a6c3118df03833/lib/api-zod/src/generated/api.ts#L3300)

Amounts are decimal strings, coverage is a fraction, and percentage fields are in percent units (50 means 50%). Preserve numerical zero separately from null and absent fields. Historical signed results and bounded section projections may omit additive fields. An unavailable monetary group may have an empty currency list. Render the label **Average transaction value** for average_transaction_value. Standardized upload maps TransactionID to event grain.
