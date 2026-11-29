import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
// Phase 10.3 fixture contract 1.3.0 is explicitly listed as compatible by the 1.4.0 schema.
// This fixture is imported only by this test and is never part of the runtime application.
import phase10Fixture from '../../../../docs/phase10/phase103/fixtures/responses.json';
import CustomerDashboard from './CustomerDashboard';

const api = vi.hoisted(() => ({
  section: vi.fn(),
  forecastPage: vi.fn(),
  directoryPage: vi.fn(),
  campaign: vi.fn(),
  exportCreate: vi.fn(),
  exportDownload: vi.fn(),
  customerDetail: vi.fn(),
  savedSections: [] as Array<Record<string, unknown>>,
  savedPayloads: {} as Record<string, Record<string, unknown> | null>,
  datasetVersion: '',
  cutoff: '',
}));

vi.mock('@workspace/api-client-react', () => ({
  getListPhase10ResultsQueryKey: () => ['phase10-results'],
  getGetPhase10ResultQueryKey: (id: string) => ['phase10-result', id],
  getGetPhase10CustomerQueryKey: (id: string, customerId: string) => ['phase10-customer', id, customerId],
  getGetPhase10SectionQueryKey: (id: string, section: string) => ['phase10-section', id, section],
  useListPhase10Results: () => ({
    data: {
      results: [{
        id: '11111111-1111-4111-8111-111111111111',
        result_id: 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
        dataset_version: api.datasetVersion,
        cutoff: api.cutoff,
        contract_version: '1.4.0',
        model_id: null,
        status: 'AVAILABLE',
        sections: api.savedSections,
        availability: [],
        section_artifact_counts: {},
      }],
    },
    isLoading: false,
    isError: false,
    refetch: vi.fn(),
  }),
  useGetPhase10Result: () => ({
    data: {
      result_id: 'synthetic-fixture-result-digest',
      dataset_version: api.datasetVersion,
      cutoff: api.cutoff,
      contract_version: '1.4.0',
      model_id: null,
      status: 'AVAILABLE',
      sections: api.savedSections,
      availability: [],
      section_artifact_counts: {},
    },
    isLoading: false,
    isError: false,
    refetch: vi.fn(),
  }),
  useGetPhase10Customer: () => ({
    data: undefined,
    isLoading: false,
    isError: false,
    refetch: vi.fn(),
  }),
  useGetPhase10Section: (resultId: string, section: string, options: { query: { enabled: boolean } }) => {
    api.section(resultId, section, options.query);
    return {
      data: options.query.enabled ? api.savedPayloads[section] ?? undefined : undefined,
      isLoading: false,
      isError: false,
      refetch: vi.fn(),
    };
  },
  pagePhase10Forecasts: api.forecastPage,
  pagePhase10Directory: api.directoryPage,
  submitPhase10Campaign: api.campaign,
  createPhase10Export: api.exportCreate,
  downloadPhase10Export: api.exportDownload,
  getPhase10Customer: api.customerDetail,
}));

const approvedExample = phase10Fixture.examples[0];
const forecastExample = phase10Fixture.examples[2];

describe('CustomerDashboard private saved results', () => {
  beforeEach(() => {
    api.section.mockReset();
    api.forecastPage.mockReset();
    api.forecastPage.mockResolvedValue({ rows: [] });
    api.directoryPage.mockReset();
    api.campaign.mockReset();
    api.exportCreate.mockReset();
    api.exportDownload.mockReset();
    api.customerDetail.mockReset();
    api.savedSections = approvedExample.modules as Array<Record<string, unknown>>;
    api.savedPayloads = approvedExample.payloads as Record<string, Record<string, unknown> | null>;
    api.datasetVersion = approvedExample.dataset_version;
    api.cutoff = approvedExample.cutoff;
  });

  it('provides keyboard-accessible navigation across every saved-result view', async () => {
    render(<CustomerDashboard />);

    const nav = screen.getByRole('navigation', { name: 'Analysis section navigation' });
    expect(within(nav).getAllByRole('button')).toHaveLength(19);
    expect(screen.getByRole('button', { name: /Executive overview/ }).getAttribute('aria-pressed')).toBe('true');
    expect(screen.getByRole('button', { name: /Adaptive RF\/RFM segmentation/ })).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: /Prediction reliability/ }));
    await waitFor(() => expect(api.section).toHaveBeenCalledWith('11111111-1111-4111-8111-111111111111', 'reliability', { enabled: true, queryKey: ['phase10-section', '11111111-1111-4111-8111-111111111111', 'reliability'] }));
    expect(screen.getByLabelText('Saved result state: NOT_REQUESTED')).toBeTruthy();
    expect(screen.getAllByText(/The saved reliability module is NOT_REQUESTED/).length).toBeGreaterThan(0);
  });

  it('renders only persisted statistics fields and keeps internal result identifiers separate', async () => {
    render(<CustomerDashboard />);

    await waitFor(() => expect(api.section).toHaveBeenCalledWith('11111111-1111-4111-8111-111111111111', 'statistics', { enabled: true, queryKey: ['phase10-section', '11111111-1111-4111-8111-111111111111', 'statistics'] }));
    await waitFor(() => expect(api.section).toHaveBeenCalledWith('11111111-1111-4111-8111-111111111111', 'insights', { enabled: true, queryKey: ['phase10-section', '11111111-1111-4111-8111-111111111111', 'insights'] }));
    const overview = screen.getByLabelText('Persisted Executive overview details');
    expect(within(overview).getByText('Customers').nextElementSibling?.textContent).toBe('72');
    expect(within(overview).getByText('Verified purchases').nextElementSibling?.textContent).toBe('1360');
    expect(screen.getByText('Saved insights state: NOT_REQUESTED')).toBeTruthy();
    expect(screen.queryByText('11111111-1111-4111-8111-111111111111')).toBeNull();
    expect(screen.queryByText('aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa')).toBeNull();
    expect(screen.getByText(/Private results are separate from the public historical research demo/)).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: /Data quality and readiness/ }));
    expect(screen.getByRole('heading', { name: 'Data quality and readiness' })).toBeTruthy();
    expect(screen.getByText('Rejected rows')).toBeTruthy();
  });

  it('renders a saved advanced behavior module using the approved repository fixture without exposing customer rows', async () => {
    const savedCustomerId = String((approvedExample.payloads.behavior?.rows as Array<Record<string, unknown>>)[0].customer_id);
    const savedArtifactId = String(approvedExample.payloads.behavior?.artifact_id);
    render(<CustomerDashboard />);

    fireEvent.click(screen.getByRole('button', { name: /Behavioral change/ }));
    await waitFor(() => expect(api.section).toHaveBeenCalledWith('11111111-1111-4111-8111-111111111111', 'behavior', { enabled: true, queryKey: ['phase10-section', '11111111-1111-4111-8111-111111111111', 'behavior'] }));

    const behaviorView = screen.getByLabelText('Persisted Behavioral change details');
    expect(within(behaviorView).getByText(/improvement: 30/)).toBeTruthy();
    expect(within(behaviorView).getByText(/deterioration: 18/)).toBeTruthy();
    expect(screen.queryByText(savedCustomerId)).toBeNull();
    expect(screen.queryByText(savedArtifactId)).toBeNull();
    expect(screen.queryByText(/"artifact_id"/)).toBeNull();
  });

  it('renders persisted purchase forecasts without exposing customer or artifact references', async () => {
    api.savedSections = forecastExample.modules as Array<Record<string, unknown>>;
    api.savedPayloads = forecastExample.payloads as Record<string, Record<string, unknown> | null>;
    api.datasetVersion = forecastExample.dataset_version;
    api.cutoff = forecastExample.cutoff;
    const forecasts = forecastExample.payloads.forecasts!;
    const reliability = forecastExample.payloads.reliability!;
    const firstTiming = (forecasts.timing as Array<Record<string, unknown>>)[0];
    const firstMonetary = (forecasts.monetary as Array<Record<string, unknown>>)[0];
    const firstReliabilityCustomerId = String((reliability.customers as Array<Record<string, unknown>>)[0].customer_id);
    const savedCustomerId = String(firstTiming.customer_id);
    const savedArtifactId = String(forecasts.artifact_id);
    const firstForecastCustomerId = String((firstMonetary.forecast as Record<string, unknown>).customer_id);
    const reliabilityArtifactId = String(reliability.artifact_id);

    render(<CustomerDashboard />);

    fireEvent.click(screen.getByRole('button', { name: /Personalized Purchase Clock/ }));
    await waitFor(() => expect(api.section).toHaveBeenCalledWith('11111111-1111-4111-8111-111111111111', 'forecasts', { enabled: true, queryKey: ['phase10-section', '11111111-1111-4111-8111-111111111111', 'forecasts'] }));
    const clockView = screen.getByLabelText('Persisted Personalized Purchase Clock details');
    expect(within(clockView).getByText('Saved purchase-clock records')).toBeTruthy();
    expect(within(clockView).getByText(/horizon days:/)).toBeTruthy();
    expect(within(clockView).getByText(/typical completed gap days:/)).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: /Purchase forecasting/ }));
    const forecastView = screen.getByLabelText('Persisted Purchase forecasting details');
    expect(within(forecastView).getByText('Saved purchase probability records')).toBeTruthy();
    expect(within(forecastView).getByText(/no purchase probability:/)).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: /Purchase value/ }));
    const valueView = screen.getByLabelText('Persisted Purchase value details');
    expect(within(valueView).getByText('Saved purchase-value records')).toBeTruthy();
    expect(within(valueView).getByText(/direct estimate amount:/)).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: /Prediction reliability/ }));
    await waitFor(() => expect(api.section).toHaveBeenCalledWith('11111111-1111-4111-8111-111111111111', 'reliability', { enabled: true, queryKey: ['phase10-section', '11111111-1111-4111-8111-111111111111', 'reliability'] }));
    const reliabilityView = screen.getByLabelText('Persisted Prediction reliability details');
    expect(within(reliabilityView).getByText('Persisted horizon evidence')).toBeTruthy();
    expect(within(reliabilityView).getByText(/score brier:/)).toBeTruthy();
    expect(screen.queryByText(savedCustomerId)).toBeNull();
    expect(screen.queryByText(firstForecastCustomerId)).toBeNull();
    expect(screen.queryByText(savedArtifactId)).toBeNull();
    expect(screen.queryByText(firstReliabilityCustomerId)).toBeNull();
    expect(screen.queryByText(reliabilityArtifactId)).toBeNull();
  });

  it('does not request a module absent from the saved result and presents its section-specific limitation', async () => {
    api.savedSections = approvedExample.modules
      .filter((module) => module.module !== 'drift') as Array<Record<string, unknown>>;
    render(<CustomerDashboard />);

    fireEvent.click(screen.getByRole('button', { name: /Dataset comparison and drift/ }));
    await waitFor(() => expect(api.section).toHaveBeenCalledWith('11111111-1111-4111-8111-111111111111', 'drift', { enabled: false, queryKey: ['phase10-section', '11111111-1111-4111-8111-111111111111', 'drift'] }));
    expect(screen.getByText('Module absent from saved result')).toBeTruthy();
    expect(screen.getByText('No persisted drift module is available in this result.')).toBeTruthy();
  });

  it('validates lookup bounds and submits only the selected result and requested IDs', async () => {
    render(<CustomerDashboard />);

    fireEvent.change(screen.getByLabelText('Customer IDs'), { target: { value: 'cust-A, cust-B' } });
    fireEvent.change(screen.getByLabelText('Horizon (days)'), { target: { value: '45' } });
    fireEvent.change(screen.getByLabelText('Currency (optional)'), { target: { value: 'GBP' } });
    fireEvent.click(screen.getByRole('button', { name: /Request customer rows/ }));

    expect(api.forecastPage).toHaveBeenCalledTimes(1);
    expect(api.forecastPage.mock.calls[0][1]).toEqual({
      output: 'purchase_probability',
      horizon_days: 45,
      customer_ids: ['cust-A', 'cust-B'],
      limit: 2,
      currency: 'GBP',
    });

    fireEvent.change(screen.getByLabelText('Customer IDs'), { target: { value: '   ' } });
    await waitFor(() => expect(screen.getByRole('button', { name: /Request customer rows/ })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: /Request customer rows/ }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Enter at least one customer ID');
    expect(api.forecastPage).toHaveBeenCalledTimes(1);

    fireEvent.change(screen.getByLabelText('Customer IDs'), {
      target: { value: Array.from({ length: 201 }, (_, index) => `synthetic-${index}`).join(',') },
    });
    await waitFor(() => expect(screen.getByRole('button', { name: /Request customer rows/ })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: /Request customer rows/ }));
    expect(await screen.findByRole('alert')).toHaveTextContent('up to 200 customer IDs');
    expect(api.forecastPage).toHaveBeenCalledTimes(1);
  });
});
