import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { beforeEach, expect, it, vi } from 'vitest';
import CleanCustomerDashboard from './CleanCustomerDashboard';

const api = vi.hoisted(() => ({
  segmentation: false,
  directory: vi.fn(),
  scopes: [] as Record<string, unknown>[],
  forecasts: vi.fn(),
  risk: null as Record<string, unknown> | null,
  timing: {} as Record<string, unknown>,
}));

vi.mock('recharts', async (importOriginal) => ({
  ...await importOriginal<typeof import('recharts')>(),
  ResponsiveContainer: () => null,
}));

vi.mock('@workspace/api-client-react', () => ({
  useGetIngestionWorkflow: () => ({}),
  useGetPhase10Customer: () => ({}),
  getListPhase10ResultsQueryKey: () => ['phase10-results'],
  reanalyzeStandardizedDataset: vi.fn(),
  useListPhase10Results: () => ({ data: { results: [{ id: 'saved-result' }] } }),
  useGetPhase10Result: () => ({ data: {
    sections: [{ module: 'statistics', state: 'AVAILABLE' }, ...(api.segmentation ? [{ module: 'segmentation', state: 'AVAILABLE' }] : [])], availability: api.scopes,
  } }),
  useGetPhase10Section: (_id: string, section: string) => ({ data: section === 'statistics' ? {
    customers: 2,
    historical_purchase_risk: api.risk,
    frequency_histogram: { 1: 1, 3: 1 },
    monthly_customer_trends: [{ month: '2025-01', status: 'partial', active_customers: 2, returning_customers: 1 }],
    monetary_kpis: { by_currency: [{ currency: 'GBP', status: 'partial', gross_purchase_revenue: '60' }] },
    monthly_revenue_trends: [{ month: '2025-01', by_currency: [{ currency: 'GBP', gross_purchase_revenue: '60' }] }],
  } : api.segmentation && section === 'segmentation' ? { sizes: { assigned: 1 }, unassigned: 2 } : undefined }),
  pagePhase10Directory: api.directory,
  pagePhase10Forecasts: api.forecasts,
  pagePhase10Section: async () => ({ rows: [
    { customer_id: 'C1', probability_no_purchase: 0.85, historical_purchase_count: 3, ...api.timing },
  ] }),
}));

function dashboard() {
  render(<QueryClientProvider client={new QueryClient()}><MemoryRouter><CleanCustomerDashboard /></MemoryRouter></QueryClientProvider>);
}

beforeEach(() => {
  api.segmentation = false;
  api.directory.mockReset().mockResolvedValue({ rows: [{ customer_id: 'C1' }] });
  api.scopes = [];
  api.risk = null;
  api.timing = {};
  api.forecasts.mockReset();
});

it('shows historical purchase risk, validation metrics and ranked customer scores', async () => {
  api.risk = { status: 'available', as_of: '2025-01-01T00:00:00Z', risk_bands: [0, 0, 0, 0, 1],
    scored_customers: 1, validation_customers: 100, roc_auc: 0.737, brier_score: 0.206 };
  dashboard();
  expect(screen.getByRole('img', { name: 'Customers by 60-day non-purchase risk' })).toBeInTheDocument();
  expect(screen.getByText('0.737')).toBeInTheDocument();
  fireEvent.click(screen.getByText('Customers ranked by 60-day non-purchase risk'));
  expect(await screen.findByRole('cell', { name: '85%' })).toBeInTheDocument();
  expect(api.forecasts).not.toHaveBeenCalled();
});

it('shows available customer and revenue charts, with detailed records linked separately', () => {
  dashboard();
  expect(screen.getByRole('img', { name: 'Active and returning customers by month' })).toBeInTheDocument();
  expect(screen.getByRole('img', { name: 'Monthly gross revenue in GBP' })).toBeInTheDocument();
  expect(screen.getByText('Customers with three or more purchases')).toBeInTheDocument();
  expect(screen.getByRole('link', { name: 'Detailed insights and reports' })).toHaveAttribute('href', '/advanced-results?result=saved-result');
  expect(screen.getByText('No approved forecasts were saved for this run.')).toBeInTheDocument();
  expect(api.forecasts).not.toHaveBeenCalled();
});

it('charts the returned model values across released horizons only', async () => {
  api.scopes = [30, 60, 90].map((day) => ({
    section: 'forecasts', output: 'purchase_probability', horizon_days: day,
    state: day === 90 ? 'NOT_REQUESTED' : 'AVAILABLE', delivered: day === 90 ? 0 : 1,
  }));
  api.forecasts.mockImplementation(async (_id, body) => ({
    rows: [{ customer_id: 'C1', value: body.horizon_days === 30 ? 0.25 : 0.5 }],
  }));
  dashboard();
  expect(await screen.findByRole('img', { name: 'Chance of a purchase by days ahead' })).toBeInTheDocument();
  await waitFor(() => expect(api.forecasts).toHaveBeenCalledTimes(2));
  expect(api.forecasts.mock.calls.map(([, request]) => request.horizon_days)).toEqual([30, 60]);
});

it('suggests a customer action only when the saved timing evidence supports one', async () => {
  api.risk = { status: 'available', as_of: '2025-01-01T00:00:00Z', risk_bands: [0, 0, 0, 0, 1],
    scored_customers: 1, validation_customers: 100, roc_auc: 0.737, brier_score: 0.206 };
  api.timing = { last_observed_purchase: '2024-11-01T00:00:00Z',
    research_timing: { delay_status: 'Past personal cadence', regularized_cadence_days: 27 } };
  dashboard();
  fireEvent.click(screen.getByText('Customers ranked by 60-day non-purchase risk'));
  fireEvent.click(await screen.findByRole('button', { name: 'C1' }));
  expect(await screen.findByText(/Their last purchase was 2024-11-01/)).toBeInTheDocument();
});

it('filters original unassigned CustomerIDs in the existing segment dropdown', async () => {
  api.segmentation = true;
  api.directory.mockResolvedValueOnce({ rows: [
    { customer_id: 'assigned-ID', segment: 'assigned' },
  ], continuation: 'next-page' }).mockResolvedValueOnce({ rows: [
    { customer_id: '0007', segment: null }, { customer_id: 'Buyer-A22', segment: null },
  ] });
  render(<QueryClientProvider client={new QueryClient()}><MemoryRouter initialEntries={['/customer-dashboard/segmentation']}>
    <Routes><Route path="/customer-dashboard/:view" element={<CleanCustomerDashboard />} /></Routes>
  </MemoryRouter></QueryClientProvider>);
  expect(api.directory).not.toHaveBeenCalled();
  expect(screen.getByRole('option', { name: 'Outside fitted segments (2)' })).toBeInTheDocument();
  fireEvent.change(screen.getByRole('combobox', { name: /^Segment$/ }), { target: { value: 'outside-fitted-segments' } });
  expect(await screen.findByRole('button', { name: '0007' })).toBeInTheDocument();
  expect(screen.getByRole('button', { name: 'Buyer-A22' })).toBeInTheDocument();
  expect(screen.queryByRole('button', { name: 'assigned-ID' })).not.toBeInTheDocument();
  expect(api.directory).toHaveBeenLastCalledWith('saved-result', { limit: 200, continuation: 'next-page' }, expect.anything());
});
