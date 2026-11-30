import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { setCsrfTokenGetter } from '@workspace/api-client-react';

const api = vi.hoisted(() => ({
  session: { active_workspace_id: 'workspace-one' } as { active_workspace_id: string | null } | undefined,
  job: { data: undefined as unknown },
  workflow: { data: undefined as unknown },
}));

vi.mock('@workspace/api-client-react', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@workspace/api-client-react')>();
  return {
    ...actual,
    useGetPlatformSession: () => ({ data: api.session, isLoading: false }),
    useGetPlatformJob: () => api.job,
    useGetIngestionWorkflow: () => api.workflow,
  };
});

import StandardizedUploadFlow from './StandardizedUploadFlow';

function SavedDashboardRoute() {
  const location = useLocation();
  return <div>Saved dashboard opened {location.search}</div>;
}

const receipt = (overrides: Record<string, unknown> = {}) => ({
  workspace_id: 'workspace-one',
  upload_id: 'upload-one',
  workflow_id: 'workflow-one',
  dataset_id: 'dataset-one',
  job_id: 'job-one',
  result_id: null,
  status: 'processing',
  validation: {
    accepted_rows: 14,
    rejected_rows: 1,
    quarantined_rows: 0,
    duplicate_rows_removed: 2,
    warnings: [],
  },
  capabilities: [
    {
      module: 'segmentation',
      status: 'available',
      reason_code: null,
      reason: 'Customer groups can be estimated from these transactions.',
      missing_requirements: [],
      eligible_customers: 5,
      total_customers: 5,
    },
    {
      module: 'revenue',
      status: 'unavailable',
      reason_code: 'NO_CURRENCY',
      reason: 'Currency information is missing.',
      missing_requirements: ['Currency'],
      eligible_customers: null,
      total_customers: 5,
    },
  ],
  ...overrides,
});

function renderFlow(path = '/upload') {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path="/upload" element={<StandardizedUploadFlow />} />
          <Route path="/customer-dashboard" element={<SavedDashboardRoute />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  api.session = { active_workspace_id: 'workspace-one' };
  api.job = { data: undefined };
  api.workflow = { data: undefined };
  localStorage.clear();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  setCsrfTokenGetter(null);
});

describe('standardized data upload', () => {
  it('sends one CSRF-protected file for automatic assessment without asking for modules or mappings', async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) =>
      new Response(JSON.stringify(receipt()), { status: 202, headers: { 'Content-Type': 'application/json' } }),
    );
    vi.stubGlobal('fetch', fetchMock);
    setCsrfTokenGetter(() => 'test-csrf-token');

    renderFlow();
    expect(screen.getByRole('heading', { name: 'Upload data' })).toBeTruthy();
    expect(screen.getByText(/60 MB \(60,000,000 bytes\)/)).toBeTruthy();
    expect(screen.queryByText('Requested analytical modules')).not.toBeInTheDocument();
    expect(screen.queryByText('Confirm mappings')).not.toBeInTheDocument();

    await user.upload(screen.getByTestId('input-standardized-upload'), new File(
      ['CustomerID,TransactionID,PurchaseDate\nc1,t1,2025-01-01'],
      'events.csv',
      { type: 'text/csv' },
    ));
    await user.click(screen.getByRole('button', { name: 'Start Analysis' }));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    const [, init] = fetchMock.mock.calls[0] as unknown as [RequestInfo | URL, RequestInit];
    expect(String(fetchMock.mock.calls[0][0])).toBe('/api/platform/phase10/standardized-upload?confirm_missing=false');
    expect(new Headers(init.headers).get('X-CSRF-Token')).toBe('test-csrf-token');
    expect(init.body).toBeInstanceOf(FormData);
    expect((init.body as FormData).get('metadata')).toBeNull();
    expect((init.body as FormData).get('file')).toBeInstanceOf(File);
    expect(await screen.findByRole('status')).toHaveTextContent('Analyzing your data');
  });

  it('waits for one confirmation before queueing the eligible analysis', async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(Response.json({ detail: {
        code: 'LIMITED_ANALYSIS_CONFIRMATION_REQUIRED',
        message: 'Continue with the available results?',
        missing_requirements: ['AvailableAt → customer segmentation and predictions.'],
      } }, { status: 409 }))
      .mockResolvedValueOnce(Response.json(receipt(), { status: 202 }));
    vi.stubGlobal('fetch', fetchMock);
    renderFlow();
    await user.upload(screen.getByTestId('input-standardized-upload'), new File(
      ['CustomerID,TransactionID,PurchaseDate\nc1,t1,2025-01-01'], 'events.csv',
    ));
    await user.click(screen.getByRole('button', { name: 'Start Analysis' }));
    expect(await screen.findByRole('region', { name: 'Missing fields' })).toHaveTextContent('AvailableAt');
    expect(fetchMock).toHaveBeenCalledTimes(1);
    await user.click(screen.getByRole('button', { name: 'Continue with available data' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Analyzing your data');
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(String(fetchMock.mock.calls[1][0])).toContain('?confirm_missing=true');
  });

  it('asks for purchase-only confirmation only after backend validation and retries with explicit metadata', async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(new Response(JSON.stringify({
        detail: {
          code: 'TRANSACTION_SEMANTICS_REQUIRED',
          message: 'Include TransactionType or confirm that the source contains purchases only.',
          missing_requirements: ['TransactionType or metadata.purchase_only'],
        },
      }), { status: 422, headers: { 'Content-Type': 'application/json' } }))
      .mockResolvedValueOnce(new Response(JSON.stringify(receipt()), { status: 202, headers: { 'Content-Type': 'application/json' } }));
    vi.stubGlobal('fetch', fetchMock);
    setCsrfTokenGetter(() => 'test-csrf-token');

    renderFlow();
    await user.upload(screen.getByTestId('input-standardized-upload'), new File(
      ['CustomerID,TransactionID,PurchaseDate\nc1,t1,2025-01-01'],
      'events.csv',
      { type: 'text/csv' },
    ));
    await user.click(screen.getByRole('button', { name: 'Start Analysis' }));
    expect(await screen.findByText('Include TransactionType or confirm that the source contains purchases only.')).toBeTruthy();
    const confirmation = screen.getByLabelText('I confirm every row in this source is a purchase.');
    expect((confirmation as HTMLInputElement).checked).toBe(false);
    await user.click(confirmation);
    await user.click(screen.getByRole('button', { name: 'Retry with confirmed information' }));

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    const [, retryInit] = fetchMock.mock.calls[1] as unknown as [RequestInfo | URL, RequestInit];
    expect(JSON.parse(String((retryInit.body as FormData).get('metadata')))).toEqual({ purchase_only: true });
  });

  it('rejects files above the exact byte limit before sending a request', async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    renderFlow();
    const tooLarge = new File([new Uint8Array(60_000_001)], 'large.csv', { type: 'text/csv' });
    await user.upload(screen.getByTestId('input-standardized-upload'), tooLarge);
    expect(await screen.findByRole('alert')).toHaveTextContent('60 MB limit (60,000,000 bytes)');
    expect(screen.getByRole('button', { name: 'Start Analysis' })).toBeDisabled();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('restores a workspace-specific saved result after reload and opens the existing dashboard', async () => {
    const user = userEvent.setup();
    localStorage.setItem('oelp.standardized-upload.v1:workspace-one', JSON.stringify(receipt({
      result_id: 'saved-result-42',
      status: 'completed',
    })));
    renderFlow();
    await user.click(await screen.findByRole('button', { name: 'Open saved analysis' }));
    expect(await screen.findByText('Saved dashboard opened ?result=saved-result-42')).toBeTruthy();
  });

  it('keeps uploads and saved results isolated when the active folder changes', async () => {
    const user = userEvent.setup();
    localStorage.setItem('oelp.standardized-upload.v1:workspace-one', JSON.stringify(receipt({
      result_id: 'result-one',
      status: 'completed',
    })));
    localStorage.setItem('oelp.standardized-upload.v1:workspace-two', JSON.stringify(receipt({
      workspace_id: 'workspace-two',
      upload_id: 'upload-two',
      workflow_id: 'workflow-two',
      job_id: 'job-two',
      result_id: 'result-two',
      status: 'completed',
    })));
    const view = renderFlow();
    expect(await screen.findByRole('button', { name: 'Open saved analysis' })).toBeTruthy();
    api.session = { active_workspace_id: 'workspace-two' };
    view.rerender(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={['/upload']}>
          <Routes>
            <Route path="/upload" element={<StandardizedUploadFlow />} />
            <Route path="/customer-dashboard" element={<SavedDashboardRoute />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    await user.click(screen.getByRole('button', { name: 'Open saved analysis' }));
    expect(await screen.findByText('Saved dashboard opened ?result=result-two')).toBeTruthy();
  });

  it('opens the saved dashboard automatically when polling discovers the completed result', async () => {
    const user = userEvent.setup();
    const fetchMock = vi.fn(async () => new Response(JSON.stringify(receipt()), {
      status: 202, headers: { 'Content-Type': 'application/json' },
    }));
    vi.stubGlobal('fetch', fetchMock);
    setCsrfTokenGetter(() => 'test-csrf-token');
    const view = renderFlow();
    await user.upload(screen.getByTestId('input-standardized-upload'), new File(
      ['CustomerID,TransactionID,PurchaseDate\nc1,t1,2025-01-01'],
      'events.csv',
      { type: 'text/csv' },
    ));
    await user.click(screen.getByRole('button', { name: 'Start Analysis' }));
    expect(await screen.findByRole('status')).toHaveTextContent('Analyzing your data');

    api.job = { data: { status: 'succeeded', stage: 'saved', error_code: null } };
    api.workflow = { data: { status: 'succeeded', result_id: 'result-from-poll', progress_stage: 'saved' } };
    view.rerender(
      <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
        <MemoryRouter initialEntries={['/upload']}>
          <Routes>
            <Route path="/upload" element={<StandardizedUploadFlow />} />
            <Route path="/customer-dashboard" element={<SavedDashboardRoute />} />
          </Routes>
        </MemoryRouter>
      </QueryClientProvider>,
    );
    expect(await screen.findByText('Saved dashboard opened ?result=result-from-poll')).toBeTruthy();
  });
});
