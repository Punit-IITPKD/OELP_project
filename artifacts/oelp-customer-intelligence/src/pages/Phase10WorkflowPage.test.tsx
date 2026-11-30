import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { setCsrfTokenGetter } from '@workspace/api-client-react';

vi.mock('./HostedApp', () => ({ readHostedCsrfToken: () => 'test-csrf-token' }));

import Phase10WorkflowPage from './Phase10WorkflowPage';

const upload = {
  id: 'e1f579ac-5e07-4d6e-ae2e-097e5b2afac4',
  file_name: 'events.csv',
  format: 'csv',
  row_count: 120,
  column_count: 4,
  status: 'staged',
  expires_at: '2026-01-01T00:00:00Z',
};

const workflow = {
  id: 'e12f9c90-9955-49a8-85b8-2dd603d6ea33',
  revision: 1,
  status: 'staged',
  progress_stage: 'staged',
  source_count: 1,
  requested_modules: ['segmentation'],
  profile: null,
  reconciliation: null,
  assessment: null,
  decision: null,
  resolution: null,
  prepared_manifest: null,
  job_id: null,
  dataset_id: null,
  dataset_version_id: null,
  result_id: null,
  error_code: null,
  created_at: '2025-01-01T00:00:00Z',
  updated_at: '2025-01-01T00:00:00Z',
  expires_at: '2025-01-08T00:00:00Z',
};

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  setCsrfTokenGetter(null);
});

describe('Phase 10 ingestion workspace', () => {
  it('creates a durable workflow from a selected private upload and sends CSRF protection', async () => {
    const user = userEvent.setup();
    const requests: Array<{ url: string; init?: RequestInit }> = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      requests.push({ url, init });
      if (url === '/api/platform/uploads') {
        return new Response(JSON.stringify({ uploads: [upload] }), { status: 200, headers: { 'Content-Type': 'application/json' } });
      }
      if (url === '/api/platform/phase10/models') {
        return new Response(JSON.stringify({ models: [] }), { status: 200, headers: { 'Content-Type': 'application/json' } });
      }
      if (url === '/api/platform/phase10/ingestions' && init?.method === 'POST') {
        return new Response(JSON.stringify(workflow), { status: 201, headers: { 'Content-Type': 'application/json' } });
      }
      if (url === '/api/platform/phase10/ingestions') {
        return new Response(JSON.stringify({ workflows: [workflow] }), { status: 200, headers: { 'Content-Type': 'application/json' } });
      }
      if (url === `/api/platform/phase10/ingestions/${workflow.id}`) {
        return new Response(JSON.stringify(workflow), { status: 200, headers: { 'Content-Type': 'application/json' } });
      }
      if (url === `/api/platform/phase10/ingestions/${workflow.id}/events`) {
        return new Response(JSON.stringify({ events: [] }), { status: 200, headers: { 'Content-Type': 'application/json' } });
      }
      if (url === `/api/platform/phase10/ingestions/${workflow.id}/capabilities`) {
        return new Response(JSON.stringify({ workflow_id: workflow.id, revision: 1, dataset_version: null, capabilities: [] }), { status: 200, headers: { 'Content-Type': 'application/json' } });
      }
      throw new Error(`Unexpected test request: ${url}`);
    });
    vi.stubGlobal('fetch', fetchMock);
    setCsrfTokenGetter(() => 'test-csrf-token');

    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={queryClient}><MemoryRouter><Phase10WorkflowPage /></MemoryRouter></QueryClientProvider>);
    await screen.findByText('events.csv');
    await user.click(screen.getByRole('checkbox', { name: 'Select events.csv' }));
    await user.click(screen.getByRole('button', { name: /create analysis workflow/i }));

    expect(await screen.findByRole('button', { name: /profile source files/i })).toBeTruthy();
    await waitFor(() => expect(requests.some((request) => request.url === '/api/platform/phase10/ingestions' && request.init?.method === 'POST')).toBe(true));
    const createRequest = requests.find((request) => request.url === '/api/platform/phase10/ingestions' && request.init?.method === 'POST');
    expect(new Headers(createRequest?.init?.headers).get('X-CSRF-Token')).toBe('test-csrf-token');
    expect(JSON.parse(String(createRequest?.init?.body))).toEqual({
      upload_ids: [upload.id],
      source_roles: { [upload.id]: 'transactions' },
      requested_modules: ['segmentation'],
    });
  });
});
