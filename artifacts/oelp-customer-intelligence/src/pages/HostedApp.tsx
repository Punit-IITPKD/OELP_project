import { FormEvent, Suspense, lazy, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Link, Navigate, NavLink, Route, Routes, useLocation, useNavigate } from 'react-router-dom';
import { useQueryClient, type Query, type QueryClient } from '@tanstack/react-query';
import {
  getGetPlatformSessionQueryKey, getGetPlatformCsrfQueryKey, getGetPlatformWorkspaceSummaryQueryKey,
  getListPlatformWorkspacesQueryKey, getListPlatformUploadsQueryKey, getListPlatformDatasetsQueryKey, getListPlatformResultsQueryKey,
  getListPlatformJobsQueryKey,
  useGetPlatformCsrf, useRegisterPlatformAccount, useLoginPlatformAccount, useGetPlatformSession,
  useRecoverPlatformAccount, useLogoutPlatformSession, useLogoutAllPlatformSessions,
  useChangePlatformPassword, useRegeneratePlatformRecoveryCodes, useDeletePlatformAccount,
  useListPlatformWorkspaces, useCreatePlatformWorkspace, useRenamePlatformWorkspace,
  useDeletePlatformWorkspace, useSelectPlatformWorkspace,
  useListPlatformUploads, useCreatePlatformUpload, useDeletePlatformUpload, useListPlatformJobs,
  useGetPlatformWorkspaceSummary, useListPlatformDatasets, useListPlatformResults,
  setCsrfTokenGetter,
} from '@workspace/api-client-react';
import type { PlatformSessionResponse } from '@workspace/api-client-react';
import { Activity, ArrowRight, BarChart3, CircleDollarSign, ClipboardList, Copy, Database, Download, FolderPlus, Gauge, LayoutDashboard, LogOut, Settings, ShieldCheck, Target, TrendingUp, UploadCloud, Users } from 'lucide-react';

const ResearchPage = lazy(() => import('../ResearchPage'));
const SegmentsPage = lazy(() => import('./SegmentsPage'));
const IntelligencePage = lazy(() => import('./IntelligencePage'));
const BehaviorPage = lazy(() => import('../BehaviorPage'));
const ForecastingPage = lazy(() => import('./ForecastingPage'));
const UploadPage = lazy(() => import('./StandardizedUploadFlow'));
const PerformancePage = lazy(() => import('./PerformancePage'));
const RevenueExposurePage = lazy(() => import('../RevenueExposurePage'));
const TrajectoryPage = lazy(() => import('../TrajectoryPage'));
const CustomerDashboard = lazy(() => import('./CleanCustomerDashboard'));
const AdvancedCustomerDashboard = lazy(() => import('./CustomerDashboard'));
const Phase10WorkflowPage = lazy(() => import('./Phase10WorkflowPage'));

let csrfInMemory: string | null = null;
export function readHostedCsrfToken() { return csrfInMemory; }

export function hostedAccessDecision(path: string, authenticated: boolean, researchAccess: boolean) {
  if (path === '/research' || ['/login', '/register', '/recover'].includes(path)) return 'public';
  if (!authenticated) return 'login';
  if (['/segments', '/intelligence', '/behavior', '/forecasting', '/model-performance', '/revenue-exposure', '/trajectories'].includes(path) && !researchAccess) return 'research';
  return 'allow';
}

function genericError() { return 'That request could not be completed. Check the details and try again.'; }
function clearPrivateState(client: ReturnType<typeof useQueryClient>) {
  csrfInMemory = null;
  client.clear();
  setCsrfTokenGetter(() => csrfInMemory);
}
export async function clearWorkspaceScopedQueries(client: QueryClient) {
  const preservedKeys = new Set([
    JSON.stringify(getGetPlatformSessionQueryKey()),
    JSON.stringify(getGetPlatformCsrfQueryKey()),
    // Workspaces belong to the account, not the active workspace. Keep this
    // list cached while removing data scoped to the workspace being left.
    JSON.stringify(getListPlatformWorkspacesQueryKey()),
  ]);
  const isWorkspaceData = (query: Query) => !preservedKeys.has(JSON.stringify(query.queryKey));
  await client.cancelQueries({ predicate: isWorkspaceData });
  client.removeQueries({ predicate: isWorkspaceData });
}
function Panel({ title, children, note, className = '' }: { title: string; children: React.ReactNode; note?: string; className?: string }) {
  return <section className={`hosted-panel ${className}`}><h2>{title}</h2>{note && <p>{note}</p>}{children}</section>;
}
function Heading({ kicker, title, description }: { kicker: string; title: string; description: string }) {
  return <header className="hosted-heading"><div><div className="hosted-kicker">{kicker}</div><h1>{title}</h1><p>{description}</p></div></header>;
}
function Alert({ children, error = false }: { children: React.ReactNode; error?: boolean }) {
  return <div className={`hosted-alert${error ? ' error' : ''}`} role={error ? 'alert' : 'status'}>{children}</div>;
}
function RecoveryCodeActions({ codes }: { codes: string[] }) {
  const [notice, setNotice] = useState('');
  const copyCodes = async () => {
    try {
      await navigator.clipboard.writeText(codes.join('\n'));
      setNotice('Copied. Clear the clipboard after storing these codes safely.');
    } catch {
      setNotice('Copy is unavailable here. Use the secure download button instead.');
    }
  };
  const downloadCodes = () => {
    const file = new Blob([`OELP recovery codes\n\n${codes.join('\n')}\n`], { type: 'text/plain;charset=utf-8' });
    const url = URL.createObjectURL(file);
    const link = document.createElement('a');
    link.href = url;
    link.download = 'oelp-recovery-codes.txt';
    link.click();
    URL.revokeObjectURL(url);
    setNotice('Download started. Store the file somewhere secure and delete extra copies.');
  };
  return <><div className="hosted-actions"><button type="button" className="button secondary" onClick={copyCodes}><Copy /> Copy codes</button><button type="button" className="button ghost" onClick={downloadCodes}><Download /> Download codes</button></div>{notice && <div className="tiny" role="status">{notice}</div>}</>;
}
function Field({ id, label, type = 'text', value, onChange, required = true, autoComplete }: {
  id: string; label: string; type?: string; value: string; onChange: (value: string) => void; required?: boolean; autoComplete?: string;
}) {
  return <div className="field"><label className="field-label" htmlFor={id}>{label}</label><input className="input" id={id} type={type} value={value} onChange={(event) => onChange(event.target.value)} required={required} autoComplete={autoComplete} /></div>;
}
export function AuthPage({ mode, onSession, csrfReady, csrfError, onRetryCsrf }: { mode: 'login' | 'register' | 'recover'; onSession: (session: PlatformSessionResponse) => void; csrfReady: boolean; csrfError?: boolean; onRetryCsrf?: () => void }) {
  const navigate = useNavigate();
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [confirmation, setConfirmation] = useState('');
  const [recoveryCode, setRecoveryCode] = useState('');
  const [error, setError] = useState('');
  const [codes, setCodes] = useState<string[] | null>(null);
  const [acknowledged, setAcknowledged] = useState(false);
  const register = useRegisterPlatformAccount({ mutation: {
    onSuccess: (result) => { csrfInMemory = result.csrf_token; onSession(result); setCodes(result.recovery_codes); },
    onError: () => setError(genericError()),
  } });
  const login = useLoginPlatformAccount({ mutation: {
    onSuccess: (result) => { csrfInMemory = result.csrf_token; onSession(result); navigate('/', { replace: true }); },
    onError: () => setError('Sign-in was not accepted. Review your username and password.'),
  } });
  const recover = useRecoverPlatformAccount({ mutation: {
    onSuccess: (result) => { csrfInMemory = result.csrf_token; onSession(result); setCodes(result.recovery_codes); },
    onError: () => setError(genericError()),
  } });
  const submit = (event: FormEvent) => {
    event.preventDefault(); setError('');
    if (mode === 'login') login.mutate({ data: { username, password } });
    if (mode === 'register') {
      if (password !== confirmation) { setError('Passwords do not match.'); return; }
      register.mutate({ data: { username, password, password_confirmation: confirmation } });
    }
    if (mode === 'recover') {
      if (password !== confirmation) { setError('Passwords do not match.'); return; }
      recover.mutate({ data: { username, password, password_confirmation: confirmation, recovery_code: recoveryCode } });
    }
  };
  const title = mode === 'login' ? 'Sign in to your workspace' : mode === 'register' ? 'Create a controlled account' : 'Recover account access';
  const busy = login.isPending || register.isPending || recover.isPending;
  if (codes) return <div className="hosted-auth">
    <aside className="hosted-auth-aside"><Brand /><h1>Your recovery codes are shown once.</h1><p>Store them securely outside this browser. OELP will not display these codes again.</p></aside>
    <div className="hosted-auth-main"><section className="hosted-auth-card">
      <h2>Recovery codes</h2><p>These codes leave this page only if you copy or download them. They are not stored in browser storage.</p>
      <div className="recovery-codes">{codes.map((code, i) => <div className="recovery-code" key={`${i}-${code}`}>{code}</div>)}</div>
      <RecoveryCodeActions codes={codes} />
      <label className="tiny"><input type="checkbox" checked={acknowledged} onChange={(event) => setAcknowledged(event.target.checked)} /> I have saved these codes securely</label>
      <div className="hosted-actions"><button className="button" disabled={!acknowledged} onClick={() => { setCodes(null); setAcknowledged(false); navigate('/', { replace: true }); }}>Continue to workspace <ArrowRight /></button></div>
    </section></div>
  </div>;
  return <div className="hosted-auth"><aside className="hosted-auth-aside"><Brand /><h1>Private customer data. A measured workspace.</h1><p>OELP keeps private staged records separate from the approved aggregate research demonstration.</p><div className="tiny">CONTROLLED CUSTOMER INTELLIGENCE · OELP</div></aside><div className="hosted-auth-main"><section className="hosted-auth-card"><div className="hosted-kicker">Secure access</div><h2>{title}</h2><p>{mode === 'recover' ? 'Use a recovery code and choose a replacement password.' : 'Access workspace records only after account authentication.'}</p>{error && <Alert error>{error}</Alert>}<form className="hosted-form" onSubmit={submit}>
    <Field id="username" label="Username" value={username} onChange={setUsername} autoComplete="username" />
    {mode === 'recover' && <Field id="recovery-code" label="Recovery code" value={recoveryCode} onChange={setRecoveryCode} autoComplete="one-time-code" />}
    <Field id="password" label={mode === 'recover' ? 'New password' : 'Password'} type="password" value={password} onChange={setPassword} autoComplete={mode === 'login' ? 'current-password' : 'new-password'} />
    {mode !== 'login' && <Field id="password-confirm" label="Confirm password" type="password" value={confirmation} onChange={setConfirmation} autoComplete="new-password" />}
    {csrfError && <Alert error>Secure sign-in setup could not be reached. Retry before submitting credentials.</Alert>}
    {csrfError && onRetryCsrf && <button type="button" className="button ghost" onClick={onRetryCsrf}>Retry secure setup</button>}
    <button className="button" disabled={busy || !csrfReady}>{busy ? 'Working…' : !csrfReady ? 'Preparing secure access…' : mode === 'login' ? 'Sign in' : mode === 'register' ? 'Create account' : 'Recover account'} <ArrowRight /></button>
  </form><div className="hosted-auth-links"><Link to="/login">Sign in</Link><Link to="/register">Create account</Link><Link to="/recover">Recover access</Link></div></section></div></div>;
}
function Brand() {
  return <Link className="hosted-brand" to="/research"><span className="hosted-mark">O</span><span>OELP Customer Intelligence</span></Link>;
}
function HostedFrame({ children, user, onLogout }: { children: React.ReactNode; user: string; onLogout: () => void }) {
  const { pathname, search } = useLocation();
  const dashboard = { pathname: '/customer-dashboard', search: pathname.includes('results') || pathname.startsWith('/customer-dashboard') ? search : '' };
  const detailed = (section: string) => {
    const params = new URLSearchParams(dashboard.search);
    params.set('section', section);
    return { pathname: '/advanced-results', search: params.toString() };
  };
  const sections = [
    ['Customer Segmentation', 'segmentation', Users], ['Customer Growth', 'growth', TrendingUp],
    ['Retention Intelligence', 'risk', Gauge], ['Personalized Purchase Clock', 'clock', Activity],
    ['Forecasts & Model Health', 'forecasts', BarChart3],
    ['Revenue Intelligence', 'revenue', CircleDollarSign], ['Business Action Centre', 'actions', Target],
  ] as const;
  return <div className="intelligence-shell">
    <aside className="intelligence-sidebar">
      <Link className="intelligence-brand" to={dashboard}><BarChart3 aria-hidden="true" /><span>Customer Intelligence<small>P115</small></span></Link>
      <nav aria-label="Workspace navigation">
        <NavLink to={dashboard}><LayoutDashboard aria-hidden="true" />Dashboard</NavLink>
        {sections.map(([title, section, Icon]) => <NavLink to={{ ...dashboard, pathname: `/customer-dashboard/${section}` }} key={section}><Icon aria-hidden="true" />{title}</NavLink>)}
        <Link to={detailed('behavioral-change')}><Activity aria-hidden="true" />Behavioural Analysis</Link>
        <NavLink to={{ pathname: '/advanced-results', search: dashboard.search }}><ClipboardList aria-hidden="true" />Detailed Insights</NavLink>
        <NavLink end to="/"><Database aria-hidden="true" />Dataset folders</NavLink>
        <NavLink to="/upload"><UploadCloud aria-hidden="true" />Upload data</NavLink>
        <NavLink to="/account"><Settings aria-hidden="true" />Account</NavLink>
        <button type="button" onClick={onLogout} aria-label="Sign out"><LogOut aria-hidden="true" />Sign out</button>
      </nav>
      <div className="intelligence-sidebar-user" aria-label={`Signed in as ${user}`}><Activity aria-hidden="true" />{user}</div>
    </aside>
    <main className="intelligence-main">{children}</main>
  </div>;
}

export function Overview() {
  const client = useQueryClient();
  const navigate = useNavigate();
  const sessionQuery = useGetPlatformSession({ query: { enabled: true, queryKey: getGetPlatformSessionQueryKey() } });
  const workspaceQuery = useListPlatformWorkspaces({ query: { enabled: true, queryKey: getListPlatformWorkspacesQueryKey() } });
  const activeId = sessionQuery.data?.active_workspace_id ?? '';
  const summary = useGetPlatformWorkspaceSummary({ query: { enabled: Boolean(activeId), queryKey: getGetPlatformWorkspaceSummaryQueryKey() } });
  const jobs = useListPlatformJobs({ query: { enabled: Boolean(activeId), queryKey: getListPlatformJobsQueryKey() } });
  const results = useListPlatformResults({ query: { enabled: Boolean(activeId), queryKey: getListPlatformResultsQueryKey() } });
  const [folderName, setFolderName] = useState('');
  const [creating, setCreating] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const destinationAfterSelect = useRef('/workspace');
  const create = useCreatePlatformWorkspace({ mutation: {
    onMutate: () => clearWorkspaceScopedQueries(client),
    onSuccess: async () => {
      setFolderName(''); setCreating(false); setError(''); setMessage('Dataset folder created.');
      await Promise.all([
        client.invalidateQueries({ queryKey: getListPlatformWorkspacesQueryKey() }),
        client.invalidateQueries({ queryKey: getGetPlatformSessionQueryKey() }),
      ]);
    },
    onError: () => setError(genericError()),
  } });
  const select = useSelectPlatformWorkspace({ mutation: {
    onMutate: () => clearWorkspaceScopedQueries(client),
    onSuccess: async () => {
      await Promise.all([
        client.invalidateQueries({ queryKey: getGetPlatformSessionQueryKey() }),
        client.invalidateQueries({ queryKey: getListPlatformWorkspacesQueryKey() }),
      ]);
      setError('');
      navigate(destinationAfterSelect.current);
    },
    onError: () => setError('This dataset folder could not be opened. Your current folder is unchanged.'),
  } });
  const openFolder = (workspaceId: string, destination: string) => {
    setError(''); setMessage('');
    if (workspaceId === activeId) { navigate(destination); return; }
    destinationAfterSelect.current = destination;
    select.mutate({ workspaceId });
  };
  const workspaces = workspaceQuery.data?.workspaces ?? sessionQuery.data?.workspaces ?? [];
  const loading = sessionQuery.isLoading || workspaceQuery.isLoading;
  const listingError = sessionQuery.isError || workspaceQuery.isError;
  const activeDataError = Boolean(activeId) && (summary.isError || jobs.isError || results.isError);
  const latestJob = jobs.data?.jobs?.[0];
  const latestResult = results.data?.results?.[0];
  return <>
    <header className="hosted-home-heading">
      <div><div className="hosted-kicker">Customer intelligence / datasets</div><h1>Your dataset folders.</h1><p>Keep each customer dataset independent. Open a folder to stage files, follow processing, or review saved analysis.</p></div>
      <button className="button hosted-create-button" type="button" onClick={() => { setCreating((value) => !value); setError(''); setMessage(''); }}><FolderPlus /> Create Dataset Folder</button>
    </header>
    {(error || message) && <Alert error={Boolean(error)}>{error || message}</Alert>}
    {creating && <form className="hosted-create-form" onSubmit={(event) => { event.preventDefault(); setError(''); create.mutate({ data: { name: folderName } }); }}>
      <div><label className="field-label" htmlFor="dataset-folder-name">New dataset folder name</label><input id="dataset-folder-name" className="input" value={folderName} onChange={(event) => setFolderName(event.target.value)} minLength={3} maxLength={80} required autoFocus placeholder="For example, Spring retail cohort" /></div>
      <button className="button" disabled={create.isPending}>{create.isPending ? 'Creating…' : 'Create folder'}</button>
      <button className="button ghost" type="button" onClick={() => { setCreating(false); setFolderName(''); }}>Cancel</button>
    </form>}
    {loading ? <div className="hosted-folder-loading" aria-label="Loading dataset folders"><div className="skeleton" /><div className="skeleton" /></div>
      : listingError ? <div className="hosted-empty hosted-folder-error" role="alert"><strong>Dataset folders could not be loaded.</strong><span>Check your connection and try again.</span><button className="button secondary" onClick={() => { void sessionQuery.refetch(); void workspaceQuery.refetch(); }}>Retry</button></div>
        : workspaces.length === 0 ? <div className="hosted-empty hosted-folder-empty"><strong>No dataset folders yet.</strong><span>Create a folder to keep an independent customer dataset and its saved analyses together.</span><button className="button" onClick={() => setCreating(true)}><FolderPlus /> Create your first folder</button></div>
          : <div className="hosted-folder-list" aria-label="Dataset folders">{workspaces.map((workspace) => {
            const isActive = workspace.id === activeId;
            return <article className={`hosted-folder${isActive ? ' is-active' : ''}`} key={workspace.id}>
              <div className="hosted-folder-main">
                <div className="hosted-folder-title"><div><span className="hosted-folder-eyebrow">Dataset folder</span><h2>{workspace.name}</h2></div>{isActive && <span className="hosted-active-marker"><i />Active</span>}</div>
                <div className="hosted-folder-meta"><span><b>Role</b>{workspace.role}</span><span><b>Created</b>{new Date(workspace.created_at).toLocaleDateString()}</span><span><b>Updated</b>{new Date(workspace.updated_at).toLocaleDateString()}</span></div>
              </div>
              <div className="hosted-folder-details">
                {isActive ? activeDataError ? <div className="hosted-folder-status is-error"><strong>Status unavailable</strong><span>Folder activity could not be loaded. Retry to view current server status.</span><button className="button ghost" onClick={() => { void summary.refetch(); void jobs.refetch(); void results.refetch(); }}>Retry status</button></div>
                  : summary.isLoading || jobs.isLoading || results.isLoading ? <div className="hosted-folder-status"><span>Loading this folder’s status…</span><div className="skeleton" /></div>
                    : <><div className="hosted-folder-counts">
                      <div><span>Staged uploads</span><strong>{summary.data?.staged_uploads}</strong></div><div><span>Datasets</span><strong>{summary.data?.datasets}</strong></div><div><span>Saved results</span><strong>{summary.data?.results}</strong></div>
                    </div><div className="hosted-folder-activity">
                      <span><b>Processing</b>{latestJob ? `${latestJob.status} · ${latestJob.stage} · ${new Date(latestJob.created_at).toLocaleString()}` : 'No processing jobs returned'}</span>
                      <span><b>Latest saved analysis</b>{latestResult ? `${latestResult.status} · ${new Date(latestResult.created_at).toLocaleString()}` : 'No saved results returned'}</span>
                    </div></>
                  : <div className="hosted-folder-inactive">Open the folder to load its status.</div>}
              </div>
              <div className="hosted-folder-actions">
                 <button className="button secondary" type="button" disabled={select.isPending} onClick={() => openFolder(workspace.id, '/upload')}>Upload Data <ArrowRight /></button>
                <button className="button secondary" type="button" disabled={select.isPending} onClick={() => openFolder(workspace.id, '/customer-dashboard')}>Saved Analysis <ArrowRight /></button>
              </div>
            </article>;
          })}</div>}
    <div className="hosted-home-footer"><div><ShieldCheck size={16} /><span>Each folder is private to this account. Aggregate research remains separate from customer records.</span></div><Link to="/settings">Rename or delete folders <ArrowRight /></Link></div>
  </>;
}
export function WorkspacePage() {
  const client = useQueryClient();
  const uploads = useListPlatformUploads({ query: { enabled: true, queryKey: getListPlatformUploadsQueryKey() } });
  const jobs = useListPlatformJobs({ query: { enabled: true, queryKey: getListPlatformJobsQueryKey() } });
  const datasets = useListPlatformDatasets({ query: { enabled: true, queryKey: getListPlatformDatasetsQueryKey() } });
  const results = useListPlatformResults({ query: { enabled: true, queryKey: getListPlatformResultsQueryKey() } });
  const [files, setFiles] = useState<File[]>([]);
  const [ingestionSessionId, setIngestionSessionId] = useState('');
  const [error, setError] = useState('');
  const create = useCreatePlatformUpload({ mutation: {
    onSuccess: (result) => { setFiles([]); setIngestionSessionId(result.ingestion_session_id); void client.invalidateQueries({ queryKey: getListPlatformUploadsQueryKey() }); },
    onError: (failure) => {
      const detail = (failure?.data as { detail?: unknown } | null)?.detail;
      if ((failure?.status === 413 || failure?.status === 422) && typeof detail === 'string' && detail.length <= 240) {
        setError(detail);
        return;
      }
      setError(failure?.status === 503
        ? 'Private upload service is temporarily unavailable. Try again shortly.'
        : 'These files could not be staged. Check the connection and try again.');
    },
  } });
  const remove = useDeletePlatformUpload({ mutation: { onSuccess: () => void client.invalidateQueries({ queryKey: getListPlatformUploadsQueryKey() }), onError: () => setError(genericError()) } });
  const existingSessions = [...new Set((uploads.data?.uploads ?? []).filter((upload) => upload.status === 'staged').map((upload) => upload.ingestion_session_id))];
  const stage = (event: FormEvent) => {
    event.preventDefault(); setError('');
    if (!files.length) { setError('Select at least one CSV or XLSX file first.'); return; }
    if (files.length > 5) { setError('Choose no more than five files per request.'); return; }
    if (files.some((file) => !['csv', 'xlsx'].includes(file.name.toLowerCase().split('.').pop() ?? ''))) { setError('Only CSV and XLSX files are supported.'); return; }
    if (files.reduce((sum, file) => sum + file.size, 0) > 60_000_000) { setError('The selected files exceed the 60 MB upload limit.'); return; }
    create.mutate({ data: { files }, params: ingestionSessionId ? { ingestion_session_id: ingestionSessionId } : undefined });
  };
  const listError = uploads.isError || jobs.isError || datasets.isError || results.isError;
  return <><Heading kicker="Workspace / records" title="Uploads, jobs, results." description="Validate and stage private files. Add multiple files to one ingestion session while it remains valid. Use the analysis workflow to profile and assess staged records." />
     <Link className="button secondary" to="/upload">Upload data <ArrowRight /></Link>
    {listError && <Alert error>Some workspace records could not be loaded. Retry by refreshing this page.</Alert>}
    <div className="hosted-grid"><Panel title="Stage data files" note="Choose up to five CSV or XLSX files, up to 60 MB total per upload."><form onSubmit={stage} className="hosted-form">
      <div className="field"><label className="field-label" htmlFor="ingestion-session">Upload workflow</label><select id="ingestion-session" className="select" value={ingestionSessionId} onChange={(event) => setIngestionSessionId(event.target.value)}><option value="">Start a new workflow</option>{existingSessions.map((sessionId) => <option key={sessionId} value={sessionId}>Continue {sessionId.slice(0, 8)}</option>)}</select></div>
      <label className="hosted-file"><UploadCloud size={22} /><strong style={{ display: 'block', marginTop: 7, color: '#355548' }}>Select private files</strong><input aria-label="CSV or XLSX files" type="file" accept=".csv,.xlsx" multiple onChange={(event) => { setFiles(Array.from(event.target.files ?? [])); setError(''); }} /></label>
      {files.length > 0 && <div className="hosted-muted">{files.length} file{files.length === 1 ? '' : 's'} selected · {(files.reduce((sum, file) => sum + file.size, 0) / 1024).toFixed(1)} KB total{files.map((file) => <div key={`${file.name}-${file.size}`}>{file.name} · {(file.size / 1024).toFixed(1)} KB</div>)}</div>}
      {error && <Alert error>{error}</Alert>}
      <button className="button" disabled={!files.length || create.isPending}>{create.isPending ? 'Validating files…' : 'Validate and stage'} <UploadCloud /></button>
    </form></Panel>
      <Panel title="Staged upload history" note="Continue a valid session by selecting it above. Expired files are removed according to account retention."><div className="hosted-list">{uploads.isLoading ? <div className="skeleton" /> : (uploads.data?.uploads ?? []).length ? uploads.data?.uploads.map((upload) => <div className="hosted-row" key={upload.id}><div><strong>{upload.file_name}</strong><small>{upload.format.toUpperCase()} · {upload.row_count.toLocaleString()} rows · {upload.column_count} columns · {upload.status}</small><small>Session {upload.ingestion_session_id.slice(0, 8)} · expires {new Date(upload.expires_at).toLocaleString()}</small></div><div className="hosted-actions" style={{ margin: 0 }}><a className="button secondary" href={`/api/platform/uploads/${upload.id}/download`}>Download</a><button className="button ghost" disabled={remove.isPending} onClick={() => { if (window.confirm(`Remove staged upload “${upload.file_name}”?`)) remove.mutate({ uploadId: upload.id }); }}>Remove</button></div></div>) : <div className="hosted-empty">No staged uploads yet. Choose one or more files to begin.</div>}</div></Panel>
      <Panel title="Analysis jobs" note="Jobs are queued from the analysis workflow. Results remain private and workspace-scoped."><div className="hosted-list">{jobs.isLoading ? <div className="skeleton" /> : (jobs.data?.jobs ?? []).length ? jobs.data?.jobs.map((job) => <div className="hosted-row" key={job.id}><div><strong>{job.kind} · {job.status}</strong><small>{job.stage} · attempt {job.attempt} · {new Date(job.created_at).toLocaleString()}</small></div><span className="badge neutral">{job.error_code ?? (job.cancellation_requested ? 'Cancellation requested' : 'Status')}</span></div>) : <div className="hosted-empty">No analysis jobs have been created.</div>}</div></Panel>
      <Panel title="Datasets and results" note="Saved analysis results are read-only."><div className="hosted-row"><div><strong>Datasets</strong><small>{datasets.data?.datasets.length ?? 0} available</small></div><span className="badge neutral">{datasets.data?.promotion_available ? 'Available' : 'Unavailable'}</span></div><div className="hosted-row"><div><strong>Results</strong><small>{results.data?.results.length ?? 0} available</small></div><span className="badge neutral">Read-only</span></div><Link className="button secondary" to="/customer-dashboard">Open customer results</Link></Panel>
    </div></>;
}

export function SettingsPage({ session }: { session: PlatformSessionResponse }) {
  const client = useQueryClient();
  const workspaceQuery = useListPlatformWorkspaces({ query: { queryKey: getListPlatformWorkspacesQueryKey(), enabled: true } });
  const workspaceId = session.active_workspace_id ?? '';
  const [name, setName] = useState('');
  const [workspaceEdit, setWorkspaceEdit] = useState<{ id: string; name: string } | null>(null);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const refreshWorkspaces = () => void client.invalidateQueries({ queryKey: getListPlatformWorkspacesQueryKey() });
  const refreshSession = () => void client.invalidateQueries({ queryKey: getGetPlatformSessionQueryKey() });
  const create = useCreatePlatformWorkspace({ mutation: { onSuccess: () => { setName(''); setMessage('Workspace created.'); refreshWorkspaces(); refreshSession(); }, onError: () => setError(genericError()) } });
  const rename = useRenamePlatformWorkspace({ mutation: {
    onSuccess: async () => {
      setWorkspaceEdit(null);
      await Promise.all([
        client.invalidateQueries({ queryKey: getListPlatformWorkspacesQueryKey() }),
        client.invalidateQueries({ queryKey: getGetPlatformSessionQueryKey() }),
      ]);
      setMessage('Workspace renamed.');
    },
    onError: () => setError(genericError()),
  } });
  const removeWorkspace = useDeletePlatformWorkspace({ mutation: { onSuccess: () => { setMessage('Workspace deleted.'); refreshWorkspaces(); refreshSession(); }, onError: () => setError(genericError()) } });
  const select = useSelectPlatformWorkspace({ mutation: {
    onMutate: () => clearWorkspaceScopedQueries(client),
    onSuccess: () => { refreshSession(); refreshWorkspaces(); setWorkspaceEdit(null); setMessage('Active workspace changed.'); },
    onError: () => setError(genericError()),
  } });
  return <><Heading kicker="Dataset folders / management" title="Manage dataset folders." description="Rename or remove folders that belong to this account. Selecting a folder changes where uploads and saved analyses are stored." />
    {(error || message) && <Alert error={!!error}>{error || message}</Alert>}
    <div className="hosted-grid"><Panel title="Your workspaces" note="Your active workspace determines where staged files are stored." className="wide">
      {workspaceQuery.isLoading ? <div className="skeleton" /> : workspaceQuery.isError ? <Alert error>Workspace list unavailable. Refresh to retry.</Alert> : <div className="hosted-list">{workspaceQuery.data?.workspaces.map((ws) => <div className="hosted-row" key={ws.id}><div><strong>{ws.name}</strong><small>{ws.role}{ws.id === workspaceId ? ' · active' : ''}</small><small>Created {new Date(ws.created_at).toLocaleString()} · updated {new Date(ws.updated_at).toLocaleString()}</small></div><div className="hosted-actions" style={{ margin: 0 }}><button className="button secondary" disabled={select.isPending || rename.isPending || ws.id === workspaceId} onClick={() => select.mutate({ workspaceId: ws.id })}>Select</button>{ws.role === 'owner' && <button className="button ghost" disabled={rename.isPending} onClick={() => { setError(''); setMessage(''); setWorkspaceEdit({ id: ws.id, name: ws.name }); }}>Edit name</button>}{ws.role === 'owner' && <button className="button ghost" onClick={() => { const confirmName = window.prompt(`Type ${ws.name} to delete this workspace`); if (confirmName === ws.name) removeWorkspace.mutate({ workspaceId: ws.id, data: { confirmation: confirmName } }); }}>Delete</button>}</div></div>)}{!workspaceQuery.data?.workspaces.length && <div className="hosted-empty">No workspaces are available.</div>}</div>}
      <form className="hosted-form-row" onSubmit={(event) => { event.preventDefault(); create.mutate({ data: { name } }); }}><div className="field"><label className="field-label" htmlFor="new-workspace">Create workspace</label><input className="input" id="new-workspace" value={name} onChange={(e) => setName(e.target.value)} minLength={3} maxLength={80} required placeholder="Workspace name" /></div><button className="button" disabled={create.isPending}>Create</button></form>
      {workspaceEdit && <form className="hosted-form-row" onSubmit={(event) => {
        event.preventDefault();
        setError('');
        setMessage('');
        rename.mutate({ workspaceId: workspaceEdit.id, data: { name: workspaceEdit.name } });
      }}><div className="field"><label className="field-label" htmlFor="rename-workspace">Rename workspace</label><input className="input" id="rename-workspace" value={workspaceEdit.name} onChange={(event) => setWorkspaceEdit({ ...workspaceEdit, name: event.target.value })} minLength={3} maxLength={80} required disabled={rename.isPending} /></div><button className="button" disabled={rename.isPending}>Save name</button><button className="button ghost" type="button" disabled={rename.isPending} onClick={() => setWorkspaceEdit(null)}>Cancel</button></form>}
    </Panel>
    </div></>;
}

export function AccountPage({ session, onLogout, onLogoutAll, onDeleted }: { session: PlatformSessionResponse; onLogout: () => void; onLogoutAll: () => void; onDeleted: () => void }) {
  const [current, setCurrent] = useState(''); const [next, setNext] = useState(''); const [confirm, setConfirm] = useState('');
  const [codes, setCodes] = useState<string[] | null>(null); const [saved, setSaved] = useState(false);
  const [deleteConfirm, setDeleteConfirm] = useState(''); const [error, setError] = useState(''); const [message, setMessage] = useState('');
  const change = useChangePlatformPassword({ mutation: { onSuccess: (data) => { csrfInMemory = data.csrf_token; setCurrent(''); setNext(''); setConfirm(''); setMessage('Password updated.'); }, onError: () => setError(genericError()) } });
  const regenerate = useRegeneratePlatformRecoveryCodes({ mutation: { onSuccess: (data) => { setCodes(data.recovery_codes); setSaved(false); setCurrent(''); }, onError: () => setError(genericError()) } });
  const del = useDeletePlatformAccount({ mutation: { onSuccess: onDeleted, onError: () => setError(genericError()) } });
  const submitPassword = (event: FormEvent) => { event.preventDefault(); setError(''); if (next !== confirm) { setError('New passwords do not match.'); return; } change.mutate({ data: { current_password: current, new_password: next, password_confirmation: confirm } }); };
  const regenerateCodes = (event: FormEvent) => { event.preventDefault(); setError(''); regenerate.mutate({ data: { current_password: current } }); };
  const deleteAccount = (event: FormEvent) => { event.preventDefault(); setError(''); del.mutate({ data: { current_password: current, confirmation: deleteConfirm } }); };
  return <><Heading kicker="Account / security" title="Keep access recoverable." description="Change credentials, rotate recovery codes, end sessions, or remove the account. Sensitive values are never persisted in this browser." />
    {(error || message) && <Alert error={!!error}>{error || message}</Alert>}
    <div className="hosted-grid"><Panel title="Account identity" note="Username-only account identity."><div className="hosted-row"><div><strong>{session.user.username}</strong><small>Account ID · {session.user.id}</small></div><span className="badge">Signed in</span></div></Panel>
    <Panel title="Change password"><form className="hosted-form" onSubmit={submitPassword}><Field id="current-password" label="Current password" type="password" value={current} onChange={setCurrent} autoComplete="current-password" /><Field id="new-password" label="New password" type="password" value={next} onChange={setNext} autoComplete="new-password" /><Field id="confirm-new-password" label="Confirm new password" type="password" value={confirm} onChange={setConfirm} autoComplete="new-password" /><button className="button" disabled={change.isPending}>Update password</button></form></Panel>
     <Panel title="Recovery codes" note="Regenerated codes replace all previous codes. They are shown only in the immediate success state.">{codes ? <>
       <div className="recovery-codes">{codes.map((code, index) => <div className="recovery-code" key={`${index}-${code}`}>{code}</div>)}</div>
       <RecoveryCodeActions codes={codes} />
       <label className="tiny"><input type="checkbox" checked={saved} onChange={(e) => setSaved(e.target.checked)} /> I have saved these codes securely</label>
       {saved && <button className="button secondary" style={{ marginTop: 12 }} onClick={() => setCodes(null)}>Acknowledge and close</button>}
     </> : <form className="hosted-form" onSubmit={regenerateCodes}><Field id="recovery-current-password" label="Current password" type="password" value={current} onChange={setCurrent} /><button className="button secondary" disabled={regenerate.isPending}>Regenerate codes</button></form>}</Panel>
     <Panel title="Sessions and account" note="Sign out of this browser or revoke every active session. Account deletion requires your current password and explicit confirmation."><div className="hosted-actions"><button className="button secondary" onClick={onLogout}>Sign out</button><button className="button ghost" onClick={onLogoutAll}>Sign out all sessions</button></div><hr style={{ border: 0, borderTop: '1px solid #e8e4d9', margin: '20px 0' }} /><form className="hosted-form" onSubmit={deleteAccount}><Field id="delete-current-password" label="Current password" type="password" value={current} onChange={setCurrent} /><Field id="delete-confirmation" label="Type DELETE to confirm account removal" value={deleteConfirm} onChange={setDeleteConfirm} /><button className="button" style={{ background: '#8b4c40' }} disabled={deleteConfirm !== 'DELETE' || del.isPending}>Delete account</button></form></Panel></div>
  </>;
}

export default function HostedApp() {
  const location = useLocation();
  const client = useQueryClient();
  const previousScope = useRef<string | null>(null);
  useEffect(() => { setCsrfTokenGetter(() => csrfInMemory); }, []);
  const sessionQuery = useGetPlatformSession({ query: { queryKey: getGetPlatformSessionQueryKey(), enabled: location.pathname !== '/research' } });
  const session = sessionQuery.data as PlatformSessionResponse | undefined;
  const scope = session ? `${session.user.id}:${session.active_workspace_id ?? ''}` : null;
  useLayoutEffect(() => {
    if (scope && previousScope.current && scope !== previousScope.current) {
      void clearWorkspaceScopedQueries(client);
    }
    previousScope.current = scope;
  }, [client, scope]);
  const csrfQuery = useGetPlatformCsrf({ query: { queryKey: getGetPlatformCsrfQueryKey(), enabled: location.pathname !== '/research' && !session } });
  useEffect(() => { if (!session && csrfQuery.data?.csrf_token) csrfInMemory = csrfQuery.data.csrf_token; }, [csrfQuery.data, session]);
  useEffect(() => { if (session?.csrf_token) csrfInMemory = session.csrf_token; }, [session?.csrf_token]);
  const navigate = useNavigate();
  const onSession = (data: PlatformSessionResponse) => {
    client.clear(); csrfInMemory = data.csrf_token;
    client.setQueryData(getGetPlatformSessionQueryKey(), data);
  };
  const logout = useLogoutPlatformSession({ mutation: { onSuccess: () => { clearPrivateState(client); navigate('/login', { replace: true }); }, onError: () => { clearPrivateState(client); navigate('/login', { replace: true }); } } });
  const logoutAll = useLogoutAllPlatformSessions({ mutation: { onSuccess: () => { clearPrivateState(client); navigate('/login', { replace: true }); }, onError: () => { clearPrivateState(client); navigate('/login', { replace: true }); } } });
  const path = location.pathname;
  if (path === '/research') return <Suspense fallback={<div className="hosted-page"><div className="hosted-wrap"><div className="skeleton" /></div></div>}><div className="hosted-page"><div className="hosted-wrap"><div className="hosted-topline"><Brand /><Link className="button" to="/login">Workspace sign in <ArrowRight /></Link></div><div className="hosted-main"><Alert><strong>Public research demo · aggregate approved evidence only.</strong> This view is separate from private customer records. No individual-level workspace data is shown here.</Alert><ResearchPage /></div></div></div></Suspense>;
  if (['/login', '/register', '/recover'].includes(path)) {
    if (session) return <Navigate to="/" replace />;
    const mode = path.slice(1) as 'login' | 'register' | 'recover';
    return <AuthPage mode={mode} onSession={onSession} csrfReady={!!csrfQuery.data?.csrf_token} csrfError={csrfQuery.isError} onRetryCsrf={() => { void csrfQuery.refetch(); }} />;
  }
  if (sessionQuery.isLoading) return <div className="hosted-page"><div className="hosted-wrap"><div className="skeleton" style={{ height: 140 }} /><div className="skeleton" style={{ marginTop: 16 }} /></div></div>;
  if (!session) return <Navigate to="/login" replace />;
  if (!session.active_workspace_id && path !== '/settings') return <Navigate to="/settings" replace />;
  const access = hostedAccessDecision(path, true, session.research_access);
  if (access === 'research') return <HostedFrame user={session.user.username} onLogout={() => logout.mutate()}><Heading kicker="Access boundary" title="Research access is not enabled." description="Historical customer pages are limited to accounts explicitly granted research access." /><Alert error>This account does not have approved access to individual historical customer records.</Alert><div className="hosted-actions"><Link className="button" to="/">Return to workspace</Link><Link className="button secondary" to="/research">Open public research demo</Link></div></HostedFrame>;
  const routeScope = path === '/settings' ? session.user.id : scope;
  return <HostedFrame user={session.user.username} onLogout={() => logout.mutate()}><Suspense fallback={<div className="skeleton" />}><Routes key={routeScope ?? 'anonymous'}>
     <Route path="/" element={<Overview />} /><Route path="/workspace" element={<WorkspacePage />} />
    <Route path="/analysis" element={<Navigate to="/upload" replace />} />
    <Route path="/advanced-analysis" element={<Phase10WorkflowPage />} />
    <Route path="/advanced-results" element={<AdvancedCustomerDashboard />} />
     <Route path="/customer-dashboard" element={<CustomerDashboard />} />
    <Route path="/customer-dashboard/:view" element={<CustomerDashboard />} />
    <Route path="/settings" element={<SettingsPage session={session} />} />
    <Route path="/account" element={<AccountPage session={session} onLogout={() => logout.mutate()} onLogoutAll={() => logoutAll.mutate()} onDeleted={() => { clearPrivateState(client); navigate('/login', { replace: true }); }} />} />
    <Route path="/segments" element={<SegmentsPage />} /><Route path="/intelligence" element={<IntelligencePage />} />
    <Route path="/behavior" element={<BehaviorPage />} /><Route path="/forecasting" element={<ForecastingPage />} />
    <Route path="/upload" element={<UploadPage />} /><Route path="/model-performance" element={<PerformancePage />} />
    <Route path="/revenue-exposure" element={<RevenueExposurePage />} /><Route path="/trajectories" element={<TrajectoryPage />} />
    <Route path="*" element={<Navigate to="/" replace />} />
  </Routes></Suspense></HostedFrame>;
}
