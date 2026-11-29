import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import HostedApp, { AuthPage, clearWorkspaceScopedQueries, hostedAccessDecision, readHostedCsrfToken, Overview, WorkspacePage, AccountPage } from './HostedApp';

const api = vi.hoisted(() => ({
  loginMutate: vi.fn(), registerMutate: vi.fn(), recoverMutate: vi.fn(), uploadMutate: vi.fn(),
  passwordMutate: vi.fn(), regenMutate: vi.fn(), deleteAccountMutate: vi.fn(), setCsrfTokenGetter: vi.fn(),
}));
vi.mock('@workspace/api-client-react', async (importOriginal) => {
  const mut = (mutate: unknown) => () => ({ mutate, isPending: false });
  const query = (data: unknown) => () => ({ data, isLoading: false, isError: false, isSuccess: true });
  const original = await importOriginal<typeof import('@workspace/api-client-react')>();
  return {
    ...original,
    setCsrfTokenGetter: api.setCsrfTokenGetter,
    getGetPlatformSessionQueryKey: () => ['session'], getGetPlatformCsrfQueryKey: () => ['csrf'],
    getGetPlatformStatusQueryKey: () => ['status'], getGetPlatformWorkspaceSummaryQueryKey: () => ['summary'],
    getListPlatformWorkspacesQueryKey: () => ['workspaces'], getListPlatformUploadsQueryKey: () => ['uploads'],
    getListPlatformJobsQueryKey: () => ['jobs'],
    getListPlatformDatasetsQueryKey: () => ['datasets'], getListPlatformResultsQueryKey: () => ['results'],
    useRegisterPlatformAccount: mut(api.registerMutate), useLoginPlatformAccount: mut(api.loginMutate),
    useRecoverPlatformAccount: mut(api.recoverMutate),
    useGetPlatformSession: query(undefined), useGetPlatformCsrf: query({ csrf_token: 'test-token' }),
    useGetPlatformWorkspaceSummary: query({ staged_uploads: 0, datasets: 0, results: 0, analysis_available: false, analysis_reason: 'Approved contract pending.' }),
    useGetPlatformStatus: query({ uploads_enabled: true, research_access: false, analysis_available: false, result_promotion_enabled: false }),
    useListPlatformUploads: query({ uploads: [] }), useListPlatformJobs: query({ jobs: [] }),
    useListPlatformDatasets: query({ datasets: [], promotion_available: false, reason: 'Pending.' }),
    useListPlatformResults: query({ results: [], analysis_available: false }),
    useCreatePlatformUpload: mut(api.uploadMutate), useDeletePlatformUpload: mut(vi.fn()),
    useListPlatformWorkspaces: query({ workspaces: [] }),
    useCreatePlatformWorkspace: mut(vi.fn()), useRenamePlatformWorkspace: mut(vi.fn()),
    useDeletePlatformWorkspace: mut(vi.fn()), useSelectPlatformWorkspace: mut(vi.fn()),
    useLogoutPlatformSession: mut(vi.fn()),
    useLogoutAllPlatformSessions: mut(vi.fn()), useChangePlatformPassword: mut(api.passwordMutate),
    useRegeneratePlatformRecoveryCodes: mut(api.regenMutate), useDeletePlatformAccount: mut(api.deleteAccountMutate),
  };
});
vi.mock('../ResearchPage', () => ({ default: () => <div>Aggregate research</div> }));

function renderHosted(ui: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}><MemoryRouter>{ui}</MemoryRouter></QueryClientProvider>);
}

describe('hosted customer intelligence boundary', () => {
  beforeEach(() => {
    api.loginMutate.mockClear(); api.registerMutate.mockClear(); api.recoverMutate.mockClear();
    api.uploadMutate.mockClear(); api.passwordMutate.mockClear();
  });

  it('keeps aggregate research public and gates private and historical routes', () => {
    expect(hostedAccessDecision('/research', false, false)).toBe('public');
    expect(hostedAccessDecision('/workspace', false, true)).toBe('login');
    expect(hostedAccessDecision('/segments', true, false)).toBe('research');
    expect(hostedAccessDecision('/segments', true, true)).toBe('allow');
    expect(hostedAccessDecision('/workspace', true, false)).toBe('allow');
  });

  it('registers the in-memory CSRF getter for pre-auth calls', async () => {
    renderHosted(<HostedApp />);
    await waitFor(() => expect(api.setCsrfTokenGetter).toHaveBeenCalled());
    const getter = api.setCsrfTokenGetter.mock.calls[0][0] as () => string | null;
    expect(getter()).toBe('test-token');
    expect(readHostedCsrfToken()).toBe('test-token');
  });

  it('clears cached workspace data while preserving session and CSRF state', async () => {
    const client = new QueryClient();
    const session = { user: { id: 'account-a' }, active_workspace_id: 'workspace-a' };
    client.setQueryData(['session'], session);
    client.setQueryData(['csrf'], { csrf_token: 'csrf-test' });
    client.setQueryData(['workspaces'], { workspaces: [{ id: 'workspace-b', name: 'Secondary workspace' }] });
    client.setQueryData(['phase10', 'results'], { results: ['private-result'] });
    client.setQueryData(['/api/platform/uploads'], { uploads: ['private-upload'] });

    await clearWorkspaceScopedQueries(client);

    expect(client.getQueryData(['session'])).toEqual(session);
    expect(client.getQueryData(['csrf'])).toEqual({ csrf_token: 'csrf-test' });
    expect(client.getQueryData(['workspaces'])).toEqual({ workspaces: [{ id: 'workspace-b', name: 'Secondary workspace' }] });
    expect(client.getQueryData(['phase10', 'results'])).toBeUndefined();
    expect(client.getQueryData(['/api/platform/uploads'])).toBeUndefined();
  });

  it('submits credentials through the account hook', async () => {
    const user = userEvent.setup();
    renderHosted(<AuthPage mode="login" onSession={vi.fn()} csrfReady />);
    await user.type(screen.getByLabelText('Username'), 'analyst');
    await user.type(screen.getByLabelText('Password'), 'private-password');
    await user.click(screen.getByRole('button', { name: /sign in/i }));
    expect(api.loginMutate).toHaveBeenCalledWith({ data: { username: 'analyst', password: 'private-password' } });
  });

  it('renders actual analysis readiness without promising unsupported outputs', () => {
    renderHosted(<Overview />);
    expect(screen.getByText(/Analysis is not ready/)).toBeTruthy();
    expect(screen.getByRole('link', { name: /open analysis workflow/i })).toBeTruthy();
  });

  it('validates one CSV or XLSX before staging and uses the generated upload hook', async () => {
    const user = userEvent.setup();
    renderHosted(<WorkspacePage />);
    const input = screen.getByLabelText('CSV or XLSX files');
    const invalid = new File(['data'], 'customers.json', { type: 'application/json' });
    fireEvent.change(input, { target: { files: [invalid] } });
    await user.click(screen.getByRole('button', { name: /validate and stage/i }));
    expect(await screen.findByText('Only CSV and XLSX files are supported.')).toBeTruthy();
    const valid = new File(['id,value'], 'customers.csv', { type: 'text/csv' });
    const second = new File(['id,value'], 'orders.csv', { type: 'text/csv' });
    fireEvent.change(input, { target: { files: [valid, second] } });
    await user.click(screen.getByRole('button', { name: /validate and stage/i }));
    expect(api.uploadMutate).toHaveBeenCalledWith({ data: { files: [valid, second] }, params: undefined });
  });

  it('submits account password controls using the generated mutation', async () => {
    const user = userEvent.setup();
    const { container } = renderHosted(<AccountPage session={{ user: { id: 'u-1', username: 'analyst' }, active_workspace_id: null, workspace_role: null, research_access: false, csrf_token: 'private', workspaces: [] }} onLogout={vi.fn()} onLogoutAll={vi.fn()} onDeleted={vi.fn()} />);
    await user.type(container.querySelector('#current-password') as HTMLInputElement, 'old-password');
    await user.type(screen.getByLabelText('New password'), 'new-password');
    await user.type(screen.getByLabelText('Confirm new password'), 'new-password');
    await user.click(screen.getByRole('button', { name: /update password/i }));
    expect(api.passwordMutate).toHaveBeenCalledWith({ data: { current_password: 'old-password', new_password: 'new-password', password_confirmation: 'new-password' } });
  });
});
