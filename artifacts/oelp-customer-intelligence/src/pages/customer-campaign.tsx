import type { Phase10CampaignConfig, Phase10ReferenceScenario } from '@workspace/api-client-react';

export type ReferenceDraft = {
  id: string;
  method: Phase10ReferenceScenario['method'];
  evidence: string;
  interpretation: string;
  limitations: string;
  amounts: string;
};

type ConstraintDraft = {
  interventionCost: string;
  costs: string;
  eligible: string;
  segments: string;
  limits: string;
};

const DECIMAL = /^(0|[1-9][0-9]*)(\.[0-9]+)?$/;
const REFERENCE_METHODS: Record<ReferenceDraft['method'], string> = {
  verified_business_plan: 'Verified business plan',
  approved_user_scenario: 'Approved user scenario',
  validated_reference_forecast: 'Validated reference forecast',
  exposure_adjusted_history: 'Exposure-adjusted history',
};

function lines(value: string) {
  return value.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
}

function keyedFields<T>(value: string, inputName: string, parse: (entry: string) => T) {
  const fields = new Map<string, T>();
  for (const line of lines(value)) {
    const columns = line.split('\t').map((item) => item.trim());
    if (columns.length !== 2 || !columns[0] || !columns[1] || fields.has(columns[0])) {
      throw new Error(inputName + ' requires a unique key and one tab-separated value per line.');
    }
    fields.set(columns[0], parse(columns[1]));
  }
  return Object.fromEntries(fields);
}

function amount(value: string): string {
  if (!DECIMAL.test(value) || value.length > 50) throw new Error('Enter a nonnegative decimal amount of at most 50 characters.');
  return value;
}

function addAmounts(left: string, right: string) {
  const [leftWhole, leftFraction = ''] = amount(left).split('.');
  const [rightWhole, rightFraction = ''] = amount(right).split('.');
  const places = Math.max(leftFraction.length, rightFraction.length);
  const leftUnits = BigInt(leftWhole + leftFraction.padEnd(places, '0'));
  const rightUnits = BigInt(rightWhole + rightFraction.padEnd(places, '0'));
  const combined = String(leftUnits + rightUnits).padStart(places + 1, '0');
  return places ? combined.slice(0, -places) + '.' + combined.slice(-places) : combined;
}

export function parseCampaignConstraints(baseCost: string, draft: ConstraintDraft): Pick<
  Phase10CampaignConfig, 'default_contact_and_intervention_cost' | 'per_customer_cost' | 'contact_eligible' | 'segments' | 'segment_limits'
> {
  const perCustomerCost = keyedFields(draft.costs, 'Customer costs', amount);
  const segments = keyedFields(draft.segments, 'Segment assignments', (value) => value);
  const limits = keyedFields(draft.limits, 'Segment limits', (value) => {
    const count = Number(value);
    if (!/^\d+$/.test(value) || !Number.isSafeInteger(count) || count > 100000) {
      throw new Error('Each segment limit must be a whole count from 0 to 100,000.');
    }
    return count;
  });
  if (Object.keys(limits).length && !Object.keys(segments).length) {
    throw new Error('Supply customer-to-segment assignments when setting segment limits.');
  }
  return {
    default_contact_and_intervention_cost: draft.interventionCost ? addAmounts(baseCost, draft.interventionCost) : amount(baseCost),
    ...(draft.costs.trim() ? { per_customer_cost: perCustomerCost } : {}),
    ...(draft.eligible.trim() ? { contact_eligible: Array.from(new Set(lines(draft.eligible))) } : {}),
    ...(draft.segments.trim() ? { segments } : {}),
    ...(draft.limits.trim() ? { segment_limits: limits } : {}),
  };
}

export function createReference(
  draft: ReferenceDraft, dataset: string, cutoff: string, days: number, currency: string,
): Phase10ReferenceScenario {
  const amounts = keyedFields(draft.amounts, 'Gross reference amounts', amount);
  const referenceId = draft.id.trim();
  const evidence = draft.evidence.trim();
  const interpretation = draft.interpretation.trim();
  if (!referenceId || !evidence || !interpretation || !Object.keys(amounts).length) {
    throw new Error('Supply a reference ID, evidence, interpretation, and at least one customer reference amount.');
  }
  if (!/^[a-f0-9]{64}$/.test(dataset) || !/(Z|\+00:00)$/.test(cutoff)) {
    throw new Error('The saved result lacks a compatible dataset version or UTC forecast origin.');
  }
  return {
    dataset_version: dataset,
    reference_id: referenceId,
    origin: cutoff,
    horizon_days: days,
    currency,
    basis: 'gross_purchase',
    method: draft.method,
    evidence,
    interpretation,
    limitations: lines(draft.limitations),
    amounts,
  };
}

export function CampaignConstraints({ value, onChange }: { value: ConstraintDraft; onChange: (value: ConstraintDraft) => void }) {
  return <details className="ci-field">
    <summary>Contact and segment constraints</summary>
    <div className="ci-directory-filters">
      <label>Separate intervention cost<input inputMode="decimal" value={value.interventionCost}
        onChange={(event) => onChange({ ...value, interventionCost: event.target.value })} /></label>
      <label>Customer cost overrides<textarea aria-label="Customer cost overrides" aria-describedby="customer-cost-help" rows={3} value={value.costs}
        onChange={(event) => onChange({ ...value, costs: event.target.value })} />
        <small id="customer-cost-help">Paste customer ID and total cost from two spreadsheet columns.</small></label>
      <label>Eligible customer IDs<textarea rows={3} value={value.eligible}
        onChange={(event) => onChange({ ...value, eligible: event.target.value })} />
        <small>One verified contact-eligible customer ID per line.</small></label>
      <label>Customer segment assignments<textarea rows={3} value={value.segments}
        onChange={(event) => onChange({ ...value, segments: event.target.value })} />
        <small>Paste customer ID and segment from two spreadsheet columns.</small></label>
      <label>Maximum contacts by segment<textarea rows={3} value={value.limits}
        onChange={(event) => onChange({ ...value, limits: event.target.value })} />
        <small>Paste segment and limit from two spreadsheet columns. Customers without an assignment are excluded when caps are set.</small></label>
    </div>
  </details>;
}

export function CampaignReferenceFields({ value, onChange }: { value: ReferenceDraft; onChange: (value: ReferenceDraft) => void }) {
  return <fieldset className="ci-export-sections">
    <legend>Gross revenue reference</legend>
    <p>Use a reviewed reference for the selected dataset, origin, horizon, and currency. The server compares customer-level gross amounts.</p>
    <div className="ci-directory-filters">
      <label>Reference ID<input required value={value.id} onChange={(event) => onChange({ ...value, id: event.target.value })} /></label>
      <label>Reference method<select value={value.method} onChange={(event) => onChange({ ...value, method: event.target.value as ReferenceDraft['method'] })}>
        {Object.entries(REFERENCE_METHODS).map(([method, label]) => <option key={method} value={method}>{label}</option>)}
      </select></label>
      <label>Reference evidence<input required value={value.evidence} onChange={(event) => onChange({ ...value, evidence: event.target.value })} /></label>
      <label>Reference interpretation<input required value={value.interpretation} onChange={(event) => onChange({ ...value, interpretation: event.target.value })} /></label>
      <label>Reference limitations<textarea rows={2} value={value.limitations}
        onChange={(event) => onChange({ ...value, limitations: event.target.value })} /><small>One limitation per line.</small></label>
      <label>Customer gross reference amounts<textarea aria-label="Customer gross reference amounts" aria-describedby="reference-gross-help" required rows={3} value={value.amounts}
        onChange={(event) => onChange({ ...value, amounts: event.target.value })} />
        <small id="reference-gross-help">Paste customer ID and gross amount from two spreadsheet columns.</small></label>
    </div>
  </fieldset>;
}
