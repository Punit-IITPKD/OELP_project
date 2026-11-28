# Canonical transaction data dictionary

Validate standalone rows with the `CanonicalTransaction` entry point in the published schema. Dataset-level observation evidence and keys are in `CanonicalDataset`. Fields absent from a row are null or take the declared unknown/default value.

| Field | Requirement and wire type | Semantics |
| --- | --- | --- |
| customer_id | Mandatory nonempty string | Opaque identifier in a named dataset or analysis namespace. Preserve leading zeros. Identity only. |
| occurred_at | Mandatory UTC date-time | Event occurrence time. Convert explicitly from verified source timezone and document DST ambiguity. |
| available_at | Conditionally mandatory UTC date-time | Earliest time the transaction was available to the model pipeline. Same time as occurrence only with source evidence. It cannot precede occurrence. Bitemporal corrections require retaining the version available at cutoff. |
| event_id, line_id | Nullable strings, conditional for event grouping and deduplication | Within the dataset, use a confirmed key, ordinarily customer plus event ID and line ID when available. Known line granularity requires an event ID. Multiple lines can share one purchase event. |
| granularity | Enum with unknown default | Event, line, or unknown. Predictive frequency and cadence require verified event reconstruction. Never count raw product lines as orders. |
| event_kind | Enum with unknown default | Purchase, return, cancellation, other or unknown. Semantics may be confirmed from source fields or documented source rules. Only valid purchase events add to purchase counts. |
| related_event_id | Optional string | Link returns or cancellations to a distinct original event when possible. Use scoped customer and event identity. |
| monetary | Nullable Money object | Decimal string in major currency units. Its basis defines gross purchase, net after adjustments or refunds. Refunds are nonpositive, gross purchase amounts nonnegative, and net may be signed. Confirm tax, discount, refund allocation and completeness policy before comparisons. |
| monetary.currency, unit_price.currency | Conditionally mandatory uppercase three-letter string in Money | Validate ISO 4217 membership using the confirmed source policy. A dataset-level currency may populate the field when verified. Preserve per-currency totals unless an audited conversion records FX source, rate, time, rounding and target currency. |
| product_id, category, channel, region | Optional nullable strings | Include if scoped and relevant. An event-only dataset has no obligation to provide product data. |
| quantity | Optional nullable decimal string | Source units per row with a documented unit basis and adjustment semantics. Signed when the confirmed source uses signed adjustments. |
| unit_price | Optional nullable Money | Nonnegative decimal major units per quantity unit, with unit_price basis and currency. |
| business_attributes | Optional flat JSON scalar map | Approved fields only. Exclude contact details, arbitrary identifiers and unrelated sensitive data. |
| Coverage.observed | Conditional start-inclusive, end-exclusive UTC time range | Distinguish observed row extrema from verified observation boundaries. Record noncontinuous observation, left truncation, and right censoring. |

Derivable concepts include event aggregation, amount from compatible quantity and unit price with documented exceptions, recency, event frequency, monetary summaries, gaps, and features produced from approved fields. Source-derived values retain rule version, parent fields, fit scope when learned, and availability evidence. A stable synthesized event key needs a confirmed grouping rule. Timestamp ties alone do not identify duplicates or distinguish repeat events.

The normalizer must verify declared uniqueness across rows, consistent event grouping and amount reconciliation. On missing keys, quarantine uncertain duplicates or publish their effect on eligible outputs. Preserve adjustments separately from purchases. Gross and net estimates must not be mixed in a comparison. Do not infer cancellation from any universal invoice prefix or treat signed quantities as a universal event classifier. The schema validates a currency's shape, while the confirmed accounting policy verifies meaning and allowed operations.
