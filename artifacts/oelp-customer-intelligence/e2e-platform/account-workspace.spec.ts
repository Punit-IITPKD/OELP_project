import { execFileSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { mkdir, readFile } from 'node:fs/promises';
import { isAbsolute, join } from 'node:path';
import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page, type Response, type TestInfo } from '@playwright/test';

async function registerSyntheticAccount(page: Page) {
  const username = `e2e-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`;
  const password = `Platform-E2E-${randomUUID()}!`;

  await page.goto('/register');
  await expect(page.getByRole('heading', { name: 'Create a controlled account' })).toBeVisible();
  await page.getByLabel('Username', { exact: true }).fill(username);
  await page.getByLabel('Password', { exact: true }).fill(password);
  await page.getByLabel('Confirm password', { exact: true }).fill(password);
  const registration = page.waitForResponse((response) => response.url().endsWith('/api/platform/auth/register')
    && response.request().method() === 'POST', { timeout: 60_000 });
  await page.getByRole('button', { name: 'Create account' }).click();
  const registered = await registration;
  expect(registered.status()).toBe(201);
  const { active_workspace_id: workspace, user } = await registered.json();

  await expect(page.getByRole('heading', { name: 'Recovery codes', exact: true })).toBeVisible();
  await expect(page.locator('.recovery-code')).toHaveCount(10);
  const recoveryCode = await page.locator('.recovery-code').first().innerText();
  await page.getByLabel('I have saved these codes securely').check();
  await page.getByRole('button', { name: 'Continue to workspace' }).click();

  await expect(page.getByLabel(`Signed in as ${username}`)).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Your dataset folders.' })).toBeVisible();
  return { username, password, recoveryCode, workspace, owner: user.id };
}

async function readJsonResponse(response: Response) {
  return { status: response.status(), body: await response.json() };
}

test('a user can register, save recovery codes, and manage a private workspace', async ({ page }) => {
  await registerSyntheticAccount(page);
  const status = await page.request.get('/api/platform/status');
  expect(status.status()).toBe(200);
  const services = await status.json();
  expect(services.governed_execution).toEqual({
    predictive_implemented: true,
    independent_test_implemented: true,
    infrastructure_available: services.analysis_available,
    scientific_readiness: 'workflow_specific',
  });
  expect(services.capabilities).toMatchObject({ governed_predictive: false, independent_test: false });

  await page.getByRole('link', { name: 'Upload data', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Upload data', exact: true })).toBeVisible();
  await expect(page.getByText('Requested analytical modules', { exact: true })).toHaveCount(0);
  await page.goto('/workspace');
  await expect(page.getByRole('heading', { name: 'Uploads, jobs, results.' })).toBeVisible();
  await page.goto('/advanced-analysis');
  await expect(page.getByRole('heading', { name: 'From private files to evidence.' })).toBeVisible();
  await expect(page.getByText(/No staged files are available/)).toBeVisible();
  await expect(page.getByRole('link', { name: 'Stage a CSV or XLSX file' })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Run this approved analysis' })).toHaveCount(0);

  await page.goto('/settings');
  await expect(page.getByRole('heading', { name: 'Manage dataset folders.' })).toBeVisible();
  // Do not mistake the in-flight initial list request for the post-create
  // refresh; the workspace screen is ready only after its current list renders.
  await expect(page.getByText('Personal workspace', { exact: true })).toBeVisible();
  const workspaceName = 'Secondary private workspace';
  await page.getByLabel('Create workspace').fill(workspaceName);
  const createResponsePromise = page.waitForResponse((response) =>
    response.url().endsWith('/api/platform/workspaces') && response.request().method() === 'POST'
  ).then(readJsonResponse);
  const workspaceListPromise = page.waitForResponse((response) =>
    response.url().endsWith('/api/platform/workspaces') && response.request().method() === 'GET'
  ).then(readJsonResponse);
  const sessionPromise = page.waitForResponse((response) =>
    response.url().endsWith('/api/platform/auth/session') && response.request().method() === 'GET'
  ).then(readJsonResponse);
  await page.getByRole('button', { name: 'Create', exact: true }).click();
  const [createResponse, workspaceListResponse, sessionResponse] = await Promise.all([
    createResponsePromise,
    workspaceListPromise,
    sessionPromise,
  ]);
  expect(createResponse.status).toBe(201);
  expect(workspaceListResponse.status).toBe(200);
  expect(sessionResponse.status).toBe(200);

  const createdWorkspace = createResponse.body;
  const workspaceList = workspaceListResponse.body;
  const session = sessionResponse.body;
  expect(createdWorkspace).toMatchObject({ name: workspaceName, role: 'owner' });
  expect(workspaceList.workspaces).toEqual(expect.arrayContaining([
    expect.objectContaining({ id: createdWorkspace.id, name: workspaceName }),
  ]));
  expect(session.active_workspace_id).toBe(createdWorkspace.id);
  const workspaceRow = (name: string) => page.locator('.hosted-row').filter({
    has: page.getByText(name, { exact: true }),
  });
  const secondary = workspaceRow(workspaceName);
  await expect(secondary.getByRole('button', { name: 'Select', exact: true })).toBeDisabled();

  const personal = workspaceList.workspaces.find((workspace: { name: string }) => workspace.name === 'Personal workspace');
  expect(personal).toBeDefined();
  await workspaceRow('Personal workspace').getByRole('button', { name: 'Edit name' }).click();
  const renamed = 'Renamed personal workspace';
  await page.getByLabel('Rename workspace').fill(renamed);
  const renameResponsePromise = page.waitForResponse((response) =>
    response.url().endsWith(`/api/platform/workspaces/${personal.id}`) && response.request().method() === 'PATCH'
  ).then(readJsonResponse);
  const renamedSessionPromise = page.waitForResponse((response) =>
    response.url().endsWith('/api/platform/auth/session') && response.request().method() === 'GET'
  ).then(readJsonResponse);
  await page.getByRole('button', { name: 'Save name' }).click();
  const [renameResponse, refreshedSession] = await Promise.all([renameResponsePromise, renamedSessionPromise]);
  expect(renameResponse.status).toBe(200);
  expect(renameResponse.body).toMatchObject({ id: personal.id, name: renamed });
  await expect(page.getByText('Workspace renamed.')).toBeVisible();
  await expect(workspaceRow(renamed)).toBeVisible();
  await expect(workspaceRow('Personal workspace')).toHaveCount(0);
  await expect(secondary.getByRole('button', { name: 'Select', exact: true })).toBeDisabled();

  expect(refreshedSession.status).toBe(200);
  expect(refreshedSession.body).toMatchObject({
    active_workspace_id: createdWorkspace.id,
    workspaces: expect.arrayContaining([
      expect.objectContaining({ id: personal.id, name: renamed }),
      expect.objectContaining({ id: createdWorkspace.id, name: workspaceName }),
    ]),
  });

  const selectedSessionPromise = page.waitForResponse((response) =>
    response.url().endsWith('/api/platform/auth/session') && response.request().method() === 'GET'
  ).then(readJsonResponse);
  await workspaceRow(renamed).getByRole('button', { name: 'Select', exact: true }).click();
  expect((await selectedSessionPromise).body).toMatchObject({ active_workspace_id: personal.id });
  await expect(workspaceRow(renamed).getByRole('button', { name: 'Select', exact: true })).toBeDisabled();
  await expect(secondary.getByRole('button', { name: 'Select', exact: true })).toBeEnabled();
  page.once('dialog', (dialog) => void dialog.accept(workspaceName));
  await secondary.getByRole('button', { name: 'Delete', exact: true }).click();
  await expect(secondary).toHaveCount(0);
  await expect(workspaceRow(renamed).getByRole('button', { name: 'Select', exact: true })).toBeDisabled();
});

function analyticalFiles(monetary: boolean) {
  const fixtureId = randomUUID().slice(0, 12);
  const rows = Array.from({ length: 24 }, (_, customer) =>
    Array.from({ length: 2 + customer % 3 }, (_, event) =>
      [`synthetic-${fixtureId}-${customer}`, `order-${fixtureId}-${customer}-${event}`, `2025-04-${String(1 + customer % 6 + event * 5).padStart(2, '0')}`])).flat();
  const fields = ['customer_id', 'event_id', 'event_date'];
  if (!monetary) return {
    rows: rows.length,
    files: [{ name: 'synthetic-timing.csv', mimeType: 'text/csv',
      buffer: Buffer.from([fields, ...rows].map((row) => row.join(',')).join('\n')) }],
  };

  const workbookWriter = [
    'import io, json, sys',
    'from openpyxl import Workbook',
    'book = Workbook()',
    'for row in json.load(sys.stdin): book.active.append(row)',
    'output = io.BytesIO()',
    'book.save(output)',
    'sys.stdout.buffer.write(output.getvalue())',
  ].join('\n');
  const files = [0, 1].map((group) => ({
    name: `synthetic-gross-${group + 1}.xlsx`,
    mimeType: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    buffer: execFileSync(process.env.OELP_BROWSER_PYTHON || 'python', ['-c', workbookWriter], {
      input: JSON.stringify([[...fields, 'gross'], ...rows.filter((_, index) => index % 2 === group)
        .map((row) => [...row, 10])]),
      timeout: 10_000,
    }),
  }));
  return { rows: rows.length, files };
}

async function verifySavedDashboard(page: Page, result: string) {
  const response = await page.request.get(`/api/platform/phase10/results/${result}`);
  expect(response.status()).toBe(200);
  const summary = await response.json() as { sections: Array<{ module: string; state: string }> };
  const persistedStates = new Map(summary.sections.map(({ module, state }) => [module, state]));
  await page.getByRole('link', { name: 'Open saved result', exact: true }).click();
  await page.getByRole('navigation', { name: 'Workspace navigation' }).getByRole('link', { name: 'Detailed Insights', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Detailed insights', exact: true })).toBeVisible();
  await expect(page.getByText('Saved module records', { exact: true })).toBeVisible();
  const navigation = page.getByRole('navigation', { name: 'Analysis section navigation' });
  const overview = navigation.getByRole('button', { name: /^Business performance summary/ });
  const detail = page.locator('.oelp-detail');
  const expectedViews = [
    ['Business performance summary', 'statistics'],
    ['Data quality', 'statistics'],
    ['Customer segments', 'segmentation'],
    ['Forecast reliability', 'reliability'],
  ] as const;
  for (const [label, module] of expectedViews) {
    const section = navigation.getByRole('button', { name: new RegExp('^' + label) });
    const state = persistedStates.get(module);
    if (!state || !['AVAILABLE', 'LIMITED', 'PARTIALLY_AVAILABLE'].includes(state)) {
      await expect(section).toHaveCount(0);
      continue;
    }
    await section.focus();
    await section.press('Enter');
    await expect(section).toHaveAttribute('aria-pressed', 'true');
    await expect(detail.getByRole('heading', { name: label, exact: true })).toBeVisible();
    await expect(detail.getByLabel(`Saved result state: ${state}`, { exact: true })).toBeVisible();
  }
  await overview.focus();
  await overview.press('Enter');
  await expect(overview).toHaveAttribute('aria-pressed', 'true');

  const capture = process.env.OELP_BROWSER_SYNTHETIC_CAPTURE_DIRECTORY;
  if (capture) {
    if (process.env.PLATFORM_TEST_DATABASE !== '1' || !isAbsolute(capture)) {
      throw new Error('Dashboard captures require an absolute directory and the disposable platform test database.');
    }
    await mkdir(capture, { recursive: true, mode: 0o700 });
    await page.evaluate(() => window.scrollTo({ top: 0 }));
    await page.screenshot({ path: join(capture, 'dashboard-desktop.png'), fullPage: true });
  }
  const desktopSize = page.viewportSize();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.evaluate(() => window.scrollTo({ top: 0 }));
  await expect(page.getByRole('heading', { name: 'Detailed insights', exact: true })).toBeVisible();
  if (capture) {
    await page.screenshot({ path: join(capture, 'dashboard-mobile.png'), fullPage: true });
  }
  const hasHorizontalOverflow = await page.evaluate(() =>
    document.documentElement.scrollWidth > window.innerWidth + 1);
  expect(hasHorizontalOverflow).toBe(false);
  const audit = await new AxeBuilder({ page })
    .withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa'])
    .analyze();
  expect(audit.violations.filter(({ impact }) => impact === 'serious' || impact === 'critical')
    .map(({ id, nodes }) => ({ id, targets: nodes.map(({ target }) => target) }))).toEqual([]);
  if (desktopSize) await page.setViewportSize(desktopSize);

  for (const format of ['pdf', 'xlsx', 'csv']) {
    await page.getByRole('combobox', { name: 'Format', exact: true }).selectOption(format, { timeout: 10_000 });
    const event = page.waitForEvent('download', {
      timeout: process.env.OELP_BROWSER_LIVE_PROVIDER === '1' ? 60_000 : 15_000,
    });
    await page.getByRole('button', { name: 'Create and download' }).click();
    const download = await event;
    expect(download.suggestedFilename()).toMatch(new RegExp(`\\.${format}$`));
    const contents = await readFile(await download.path());
    if (format === 'pdf') expect(contents.subarray(0, 5).toString()).toBe('%PDF-');
    else if (format === 'xlsx') expect(contents.subarray(0, 2).toString()).toBe('PK');
    else {
      expect(contents.toString()).toMatch(/^statistics,aggregate,customers,24,/m);
      expect(contents.toString()).toMatch(/^statistics,aggregate,verified_purchases,72,/m);
    }
  }
}

test('standardized upload publishes the dashboard and re-analyzes its retained source', async ({ page }) => {
  await registerSyntheticAccount(page);
  await page.goto('/analysis');
  await expect(page).toHaveURL(/\/upload$/);
  await page.getByTestId('input-standardized-upload').setInputFiles({
    name: 'standardized-sparse.csv',
    mimeType: 'text/csv',
    buffer: Buffer.from('CustomerID,TransactionID,PurchaseDate,TransactionType\nC1,T1,2025-01-01T00:00:00Z,Purchase\n'),
  });
  await page.getByLabel(/This file contains every purchase/).check();
  await page.getByRole('button', { name: 'Start Analysis', exact: true }).click();
  await page.getByRole('button', { name: 'Continue with available data' }).click();
  await expect(page).toHaveURL(/customer-dashboard\?result=/, { timeout: 50_000 });
  await expect(page.getByRole('heading', { name: 'Customer Intelligence Dashboard' })).toBeVisible();
  await expect(page.getByText(/At least \d+ days of purchase history/)).toBeVisible();
  const prior = new URL(page.url()).searchParams.get('result');
  const pending = page.waitForResponse((response) => response.url().endsWith('/reanalyze') && response.request().method() === 'POST');
  await page.getByRole('button', { name: 'Re-analyze Dataset' }).click();
  expect((await pending).status()).toBe(202);
  await page.waitForURL((url) => url.pathname === '/customer-dashboard' && url.searchParams.get('result') !== prior);
  expect((await page.request.get(`/api/platform/phase10/results/${prior}/sections/statistics`)).status()).toBe(200);
});

function functionalFiles() {
  const prefix = randomUUID().slice(0, 12);
  const patterns = [[4, 4, 1, 1, 1, 1, 1, 1], [1, 1, 4, 4, 1, 1, 1, 1], [1, 1, 1, 1, 1, 1, 4, 4]];
  const records = Array.from({ length: 72 }, (_, index) => {
    const customer = `${prefix}-functional-${index}`;
    return [[customer, `${customer}-initial`, '2025-04-01'], ...patterns[index % patterns.length].flatMap((count, bin) =>
      Array.from({ length: count }, (_, purchase) => {
        const date = new Date(Date.UTC(2025, 6, 1 - 56 + 7 * bin + purchase));
        return [customer, `${customer}-${bin}-${purchase}`, date.toISOString().slice(0, 10)];
      }))];
  }).flat();
  return { rows: records.length, files: [{ name: 'synthetic-functional.csv', mimeType: 'text/csv',
    buffer: Buffer.from([['customer_id', 'event_id', 'event_date'], ...records].map((row) => row.join(',')).join('\n')) }] };
}

test('comparable descriptive workflows show saved distribution and behavior evidence', async ({ page }) => {
  const liveProvider = process.env.OELP_BROWSER_LIVE_PROVIDER === '1';
  test.setTimeout(liveProvider ? 600_000 : 120_000);
  page.setDefaultTimeout(liveProvider ? 75_000 : 20_000);
  await registerSyntheticAccount(page);
  const { files: [base] } = functionalFiles();
  const appended = Buffer.from(`customer_id,event_id,event_date\n${randomUUID()},${randomUUID()},2025-06-30\n`);

  async function prepareBehavior(name: string, buffer: Buffer, append = false) {
    await page.goto('/workspace');
    await page.getByLabel('CSV or XLSX files').setInputFiles({ name, mimeType: 'text/csv', buffer });
    await page.getByRole('button', { name: 'Validate and stage' }).click();
    await page.goto('/advanced-analysis');
    if (append) {
      await page.locator('button.phase10-workflow-choice').filter({ hasText: /completed/ }).click();
      const sources = page.locator('.phase10-reassessment');
      await sources.getByRole('checkbox', { name: new RegExp(name) }).check();
      await sources.getByRole('button', { name: 'Create successor revision' }).click();
    } else {
      await page.getByRole('checkbox', { name: `Select ${name}` }).check();
      await page.getByRole('checkbox', { name: 'Segmentation and descriptive summaries' }).uncheck();
      await page.getByRole('checkbox', { name: 'Behavior change', exact: true }).check();
      await page.getByRole('button', { name: 'Create analysis workflow' }).click();
    }
    await page.getByRole('button', { name: 'Profile source files' }).click();
    const profiles = page.locator('.phase10-source-card');
    await expect(profiles).toHaveCount(append ? 2 : 1);
    for (const profile of await profiles.all()) {
      await profile.getByLabel('Customer identifier', { exact: true }).selectOption('customer_id');
      await profile.getByLabel('Transaction or event identifier', { exact: true }).selectOption('event_id');
      await profile.getByLabel('Event timestamp', { exact: true }).selectOption('event_date');
      await profile.getByRole('checkbox', { name: /contains completed purchases only/ }).check();
      await profile.getByRole('checkbox', { name: /workspace-scoped linkage key/ }).check();
      await profile.getByRole('checkbox', { name: /point-in-time availability time/ }).check();
    }
    await page.getByRole('checkbox', { name: append ? /files share compatible customer identifiers/ : /identifiers and transaction grain are compatible/ }).check();
    await page.getByLabel('Observed start (UTC date)').fill('2025-04-01');
    await page.getByLabel('Observed end, exclusive (UTC date)').fill('2025-07-01');
    await page.getByLabel('Boundary source').selectOption('user_confirmed');
    await page.getByLabel('Timezone / boundary evidence').fill('Controlled synthetic UTC observations');
    await page.getByRole('button', { name: 'Confirm mappings and reconcile' }).click();
    await page.getByLabel('Analysis cutoff date (00:00 UTC)').fill('2025-07-01');
    await page.getByLabel('Comparable observation window (days)').fill('28');
    await page.getByRole('button', { name: 'Assess data sufficiency' }).click();
    await page.getByRole('checkbox', { name: 'Select this module for preparation' }).check();
    await page.getByRole('button', { name: 'Prepare selected ready modules' }).click();
    await page.getByRole('button', { name: 'Prepare private dataset' }).click();
    await expect(page.getByRole('heading', { name: '5. Governed analysis execution' })).toBeVisible();
  }

  async function runDescriptive() {
    await page.getByLabel('Run cutoff (00:00 UTC)').fill('2025-07-01');
    const submitted = page.waitForResponse((response) => response.url().endsWith('/run') && response.request().method() === 'POST');
    await page.getByRole('button', { name: 'Run this approved analysis' }).click();
    expect((await submitted).status()).toBe(202);
    const resultLink = page.getByRole('link', { name: 'Open saved result', exact: true });
    await expect(resultLink).toBeVisible({ timeout: liveProvider ? 180_000 : 40_000 });
    return (await resultLink.getAttribute('href'))?.split('result=')[1] ?? '';
  }

  await prepareBehavior('synthetic-comparison-baseline.csv', base.buffer);
  const baseline = await runDescriptive();
  await prepareBehavior('synthetic-comparison-append.csv', appended, true);
  const runSections = page.getByRole('group', { name: 'Run sections' });
  await runSections.getByRole('checkbox', { name: 'Dataset comparison and drift' }).check();
  await page.getByLabel('Authorized saved comparison result').selectOption(baseline);
  await page.getByLabel('Comparison purpose').selectOption('distribution');
  const current = await runDescriptive();
  const response = await page.request.get(`/api/platform/phase10/results/${current}/sections/drift`);
  expect(response.status()).toBe(200);
  expect(await response.json()).toMatchObject({ current_population: 73, reference_population: 72, performance_brier_change: {} });
  await page.getByRole('link', { name: 'Open saved result', exact: true }).click();
  await page.getByRole('navigation', { name: 'Workspace navigation' }).getByRole('link', { name: 'Detailed Insights', exact: true }).click();
  const nav = page.getByRole('navigation', { name: 'Analysis section navigation' });
  await nav.getByRole('button', { name: /^Dataset changes/ }).click();
  await expect(page.getByRole('heading', { name: 'Dataset composition change' })).toBeVisible();
  const population = page.getByRole('region', { name: 'Comparable populations' }).getByRole('row')
    .filter({ has: page.getByRole('rowheader', { name: 'Population', exact: true }) });
  await expect(population.getByRole('cell')).toHaveText(['72', '73']);
  await nav.getByRole('button', { name: /^Changes in customer behavior/ }).click();
  await expect(page.getByRole('group', { name: 'Behavioral change groups' })).toBeVisible();
});

const controlledProfiles = process.env.OELP_BROWSER_SYNTHETIC_PROFILE_DIRECTORY;
const controlledCheckpoint = process.env.OELP_BROWSER_SYNTHETIC_CHECKPOINT_FILE;
const analyticalSources = ['timing-only CSV', 'two monetary XLSX sources', 'functional trajectories'];
if (process.env.OELP_BROWSER_LIVE_PROVIDER === '1' && controlledProfiles) {
  analyticalSources.push('governed timing prediction', 'governed monetary campaigns', 'governed selected explanations', 'governed mature cohorts',
    'governed frozen monitoring', 'supported lifecycle transitions', 'governed retention forecast');
}

function runSyntheticReview(action: 'fixture' | 'review' | 'fixture-supplement' | 'review-supplement', namespace: string,
  flavor: 'timing' | 'monetary' | 'monitoring', metadata: string[] = []) {
  if (!controlledProfiles || !isAbsolute(controlledProfiles)) {
    throw new Error('The controlled review requires an absolute path to the restricted profiles.');
  }
  const uvArgs = ['run', '--no-project', '--python', '3.11', '--with-requirements', 'requirements-ci.txt', 'python'];
  const scope = action.startsWith('review') ? ['-m', 'api.platform.runtime_config', 'run', 'operator', '--private-dir', controlledProfiles] : [];
  return JSON.parse(execFileSync('uv', [...uvArgs, ...scope, 'tests/phase10/browser_synthetic_review.py', action, namespace, flavor, ...metadata], {
    cwd: join(process.cwd(), '..', '..'), encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'],
    maxBuffer: 4_000_000, timeout: action === 'review' && flavor === 'monetary' ? 600_000 : 180_000,
  }));
}

async function selectOriginalHorizon(page: Page) {
  const horizons = page.getByRole('group', { name: 'Run forecast horizons' });
  if (await horizons.isVisible()) {
    for (const option of await horizons.getByRole('checkbox').all()) {
      const label = await option.evaluate((input) => input.parentElement?.textContent?.trim());
      await option.setChecked(label?.startsWith('7 days') === true);
    }
  }
}

async function submitAndOpenSavedResult(page: Page, priorId?: string) {
  const submitted = page.waitForResponse((response) => response.url().endsWith('/run') && response.request().method() === 'POST');
  await page.getByRole('button', { name: 'Run this approved analysis' }).click();
  const response = await submitted;
  expect(response.status(), await response.text()).toBe(202);
  const link = page.getByRole('link', { name: 'Open saved result', exact: true });
  let resultId = '';
  await expect.poll(async () => {
    const href = await link.getAttribute('href', { timeout: 1_000 }).catch(() => null);
    resultId = href?.match(/^\/customer-dashboard\?result=([0-9a-f-]{36})$/i)?.[1] ?? '';
    return Boolean(resultId && resultId !== priorId);
  }, { timeout: 420_000, intervals: [2_000, 4_000, 6_000], message: 'The submitted job must publish its own saved result' }).toBe(true);
  return resultId;
}

async function verifyFrozenMonitoring(page: Page, namespace: string, owner: string, workspace: string, baselineResult: string) {
  const supplemental = 'synthetic-monitoring-append.csv';
  const buffer = Buffer.from(runSyntheticReview('fixture-supplement', namespace, 'monitoring').bytes);
  await page.goto('/workspace');
  await page.getByLabel('CSV or XLSX files').setInputFiles({ name: supplemental, mimeType: 'text/csv', buffer });
  await page.getByRole('button', { name: 'Validate and stage' }).click();
  await page.goto('/advanced-analysis');
  await page.locator('button.phase10-workflow-choice').filter({ hasText: /completed/ }).click();
  const append = page.locator('.phase10-reassessment');
  await append.getByRole('checkbox', { name: /synthetic-monitoring-append/ }).check();
  const revision = page.waitForResponse((response) => response.url().endsWith('/reassess') && response.request().method() === 'POST');
  await append.getByRole('button', { name: 'Create successor revision' }).click();
  const successor = await (await revision).json();
  expect(successor.revision).toBe(2);
  await page.getByRole('button', { name: 'Profile source files' }).click();
  const profiles = page.locator('.phase10-source-card');
  await expect(profiles).toHaveCount(2);
  for (const profile of await profiles.all()) {
    await profile.getByLabel('Customer identifier', { exact: true }).selectOption('customer_id');
    await profile.getByLabel('Transaction or event identifier', { exact: true }).selectOption('event_id');
    await profile.getByLabel('Event timestamp', { exact: true }).selectOption('event_date');
    await profile.getByLabel('Purchase, return, or cancellation type', { exact: true }).selectOption('Type');
    await profile.getByLabel('Completed purchase label', { exact: true }).fill('purchase');
    await profile.getByLabel('Amount representation', { exact: true }).selectOption('none');
    await profile.getByRole('checkbox', { name: /workspace-scoped linkage key/ }).check();
    await profile.getByRole('checkbox', { name: /point-in-time availability time/ }).check();
  }
  await page.getByRole('checkbox', { name: /files share compatible customer identifiers/ }).check();
  await page.getByLabel('Observed start (UTC date)').fill('2025-01-01');
  await page.getByLabel('Observed end, exclusive (UTC date)').fill('2025-07-15');
  await page.getByLabel('Boundary source').selectOption('user_confirmed');
  await page.getByLabel('Timezone / boundary evidence').fill('Synthetic observation fixture generated in UTC');
  await page.getByLabel('Right censoring', { exact: true }).selectOption('known');
  await page.getByRole('button', { name: 'Confirm mappings and reconcile' }).click();
  await page.getByLabel('Analysis cutoff date (00:00 UTC)').fill('2025-07-15');
  await page.getByLabel('Comparable observation window (days)').fill('28');
  await page.getByLabel('Proposed horizon for Purchase Clock and purchase probability (days)').fill('7');
  await page.getByRole('button', { name: 'Assess data sufficiency' }).click();
  const ready = page.getByRole('checkbox', { name: 'Select this module for preparation' });
  await expect(ready).toHaveCount(2);
  for (const option of await ready.all()) await option.check();
  await page.getByRole('button', { name: 'Prepare selected ready modules' }).click();
  await page.getByRole('button', { name: 'Prepare private dataset' }).click();
  await expect(page.getByRole('heading', { name: '5. Governed analysis execution' })).toBeVisible();
  const source = runSyntheticReview('review-supplement', namespace, 'monitoring', [owner, workspace, successor.id]);
  await page.getByRole('button', { name: 'Refresh', exact: true }).click();
  const sections = page.getByRole('group', { name: 'Run sections' });
  await sections.getByRole('checkbox', { name: 'Prediction explanations' }).uncheck();
  await sections.getByRole('checkbox', { name: 'Prediction reliability' }).uncheck();
  await sections.getByRole('checkbox', { name: 'Timing and monetary forecasts' }).check();
  await page.getByRole('checkbox', { name: /^Purchase probability/ }).check();
  await page.getByLabel('Execution operation').selectOption('monitor');
  await page.getByLabel('Trusted evidence returned for this workflow').selectOption(source.certificate);
  let model = page.getByLabel('Saved governed model');
  await model.selectOption((await model.getByRole('option', { name: /^Other workflow/ }).getAttribute('value')) ?? '');
  await page.getByLabel('Monitoring interval origin').fill('2025-07-01');
  await page.getByLabel('Labels available at').fill('2025-07-08');
  await page.getByLabel('Run cutoff (00:00 UTC)', { exact: true }).fill('2025-07-15');
  await page.getByRole('checkbox', { name: /I explicitly authorize the independent TEST/ }).check();
  await selectOriginalHorizon(page);
  const monitoringResult = await submitAndOpenSavedResult(page);
  const summary = await (await page.request.get(`/api/platform/phase10/results/${monitoringResult}`)).json();
  expect(summary.model_id).toMatch(/^[a-f0-9]{64}$/);

  await sections.getByRole('checkbox', { name: 'Dataset comparison and drift' }).check();
  await page.getByLabel('Execution operation').selectOption('predict');
  await page.getByLabel('Authorized saved comparison result').selectOption(baselineResult);
  await page.getByLabel('Comparison purpose').selectOption('predictive_performance');
  model = page.getByLabel('Saved governed model');
  await model.selectOption((await model.getByRole('option', { name: /^This workflow/ }).getAttribute('value')) ?? '');
  await page.getByLabel('Run cutoff (00:00 UTC)', { exact: true }).fill('2025-07-15');
  await selectOriginalHorizon(page);
  await page.getByRole('button', { name: 'Confirm exact prediction request' }).click();
  await expect(page.getByRole('button', { name: 'Exact request confirmed' })).toBeVisible();
  const comparison = await submitAndOpenSavedResult(page, monitoringResult);
  const result = await page.request.get(`/api/platform/phase10/results/${comparison}/sections/drift`);
  expect(result.status()).toBe(200);
  const drift = await result.json();
  expect(drift.performance_brier_change).toMatchObject({ 7: expect.any(Number) });
  expect(drift.performance_log_loss_change).toMatchObject({ 7: expect.any(Number) });
  await page.getByRole('link', { name: 'Open saved result', exact: true }).click();
  await page.getByRole('navigation', { name: 'Workspace navigation' }).getByRole('link', { name: 'Detailed Insights', exact: true }).click();
  await page.getByRole('navigation', { name: 'Analysis section navigation' }).getByRole('button', { name: 'Dataset comparison and drift' }).click();
  await expect(page.getByRole('region', { name: 'Selected result minus baseline' })).toBeVisible();
  return { horizon: 7, brier_change: drift.performance_brier_change['7'], log_loss_change: drift.performance_log_loss_change['7'] };
}

function syntheticCheckpoint(action: 'save-checkpoint' | 'read-checkpoint', payload?: unknown) {
  if (!controlledCheckpoint || !isAbsolute(controlledCheckpoint)) throw new Error('The synthetic checkpoint path must be absolute.');
  try {
    const value = execFileSync('uv', ['run', '--no-project', '--python', '3.11', '--with-requirements', 'requirements-ci.txt',
      'python', 'tests/phase10/browser_synthetic_review.py', action, controlledCheckpoint], {
      cwd: join(process.cwd(), '..', '..'), encoding: 'utf8', stdio: ['pipe', 'pipe', 'ignore'],
      input: payload === undefined ? undefined : JSON.stringify(payload), timeout: 45_000,
    });
    return action === 'read-checkpoint' ? JSON.parse(value) : undefined;
  } catch {
    throw new Error('Private synthetic checkpoint access failed. Check its profile path and local user permissions.');
  }
}

async function verifyCampaigns(page: Page, originalUrl: string, testInfo: TestInfo) {
  await page.getByRole('button', { name: 'Apply filters' }).click();
  await page.getByLabel('Forecast output').selectOption('purchase_probability');
  await page.getByLabel('Forecast horizon').selectOption('7');
  const forecast = page.waitForResponse((response) => response.request().method() === 'POST' && response.url().endsWith('/customers'));
  await page.getByRole('button', { name: /Request saved forecasts/ }).click();
  const rows = (await (await forecast).json()).rows as Array<{ value: number | null; customer_id: string }>;
  const candidates = rows.filter((row) => row.value !== null && row.value <= .99).slice(0, 20).map((row) => row.customer_id);
  expect(candidates).toHaveLength(20);
  const strategies = ['nonpurchase_risk', 'expected_gross', 'exposure', 'revenue_weighted_risk', 'hypothetical_value_per_cost'];
  const outcomes = [];
  for (const ranking of strategies) {
    const form = page.locator('form').filter({ has: page.getByRole('heading', { name: 'Submit a retention campaign scenario' }) });
    await form.getByLabel('Campaign ranking').selectOption(ranking);
    await form.getByLabel('Campaign horizon').selectOption('7');
    if (ranking === 'nonpurchase_risk') await form.getByLabel('Campaign budget currency').fill('GBP');
    else await form.getByLabel('Campaign currency').selectOption('GBP');
    await form.getByLabel('Maximum contacts', { exact: true }).fill('2');
    await form.getByLabel('Default contact and intervention cost').fill('0.25');
    await form.getByLabel('Scenario ID').fill(ranking);
    await form.getByLabel('Scenario budget').fill('1.00');
    await form.getByLabel('Absolute probability gain').fill('0.01');
    await form.getByText('Contact and segment constraints').click();
    await form.getByLabel('Eligible customer IDs').fill(candidates.join('\n'));
    await form.getByLabel('Customer segment assignments').fill(candidates.map((id) => `${id}\tcohort-a`).join('\n'));
    await form.getByLabel('Maximum contacts by segment').fill('cohort-a\t1');
    if (ranking === 'exposure') {
      await form.getByLabel('Reference ID', { exact: true }).fill('synthetic-plan');
      await form.getByLabel('Reference evidence', { exact: true }).fill('Reviewed synthetic budget');
      await form.getByLabel('Reference interpretation', { exact: true }).fill('Gross shortfall against synthetic reference');
      await form.getByLabel('Customer gross reference amounts').fill(candidates.map((id) => `${id}\t1000`).join('\n'));
    }
    await form.getByRole('checkbox', { name: /Approve the retention-optimization dependency/ }).check();
    const submitted = page.waitForResponse((response) => response.request().method() === 'POST' && response.url().endsWith('/retention/scenarios'), { timeout: 120_000 });
    await form.getByRole('button', { name: 'Submit scenario' }).click();
    expect((await submitted).status()).toBe(202);
    const saved = page.getByRole('link', { name: 'Open saved allocation' });
    await expect(saved).toBeVisible({ timeout: 420_000 });
    const result = new URL((await saved.getAttribute('href')) ?? '', originalUrl).searchParams.get('result');
    expect(result).toBeTruthy();
    const data = await page.request.get(`/api/platform/phase10/results/${result}/sections/retention`);
    expect(data.status()).toBe(200);
    const aggregate = await data.json();
    expect(aggregate).toMatchObject({ currency: 'GBP', ranking, scenarios: [expect.objectContaining({ selected_count: 1, remaining_budget: '0.75' })] });
    const accounting = aggregate.scenarios[0].accounting;
    expect(accounting.requested).toBe(530);
    expect(accounting.missing_input + accounting.scientific_eligible).toBe(530);
    expect(accounting.contact_excluded + accounting.operationally_permitted).toBe(accounting.scientific_eligible);
    expect(accounting.budget_excluded + accounting.allocation_limit_excluded + accounting.selected).toBe(accounting.considered);
    if (ranking === 'exposure') expect(accounting.missing_input).toBe(510);
    else expect(accounting.contact_excluded).toBeGreaterThan(0);
    const outcome = { ranking, currency: 'GBP', selected: 1, remaining_budget: '0.75',
      contact_excluded: accounting.contact_excluded, missing_input: accounting.missing_input,
      allocation_limit_excluded: accounting.allocation_limit_excluded };
    outcomes.push(outcome);
    await testInfo.attach(`campaign-${ranking}`, { body: JSON.stringify(outcome), contentType: 'application/json' });
    await saved.click();
    await expect(page.getByRole('heading', { name: 'Saved campaign allocation' })).toBeVisible();
    await page.goto(originalUrl);
  }
  return outcomes;
}

for (const source of analyticalSources) {
  const governedMoney = source === 'governed monetary campaigns';
  const governedMonitoring = source === 'governed frozen monitoring';
  const governedExplanations = source === 'governed selected explanations' || governedMonitoring;
  const governedCohorts = source === 'governed mature cohorts';
  const governedRetention = source === 'governed retention forecast';
  const lifecycle = source === 'supported lifecycle transitions';
  const monetary = source === 'two monetary XLSX sources' || governedMoney;
  const functional = source === 'functional trajectories';
  const governed = source === 'governed timing prediction' || governedMoney || governedExplanations || governedCohorts || governedRetention;
  const cadenceFixture = governed || lifecycle;
  test(`${source} run to a private saved result and gate predictive output`, async ({ page, browser }, testInfo) => {
    const liveProvider = process.env.OELP_BROWSER_LIVE_PROVIDER === '1';
    test.setTimeout(governedMonitoring ? 2_400_000 : governedMoney || governedExplanations ? 1_800_000 : governed ? 900_000 : liveProvider ? 420_000 : 120_000);
    page.setDefaultTimeout(liveProvider ? 75_000 : 20_000);
    if (governedMoney && controlledCheckpoint && process.env.OELP_BROWSER_SYNTHETIC_RESUME === '1') {
      const checkpoint = syntheticCheckpoint('read-checkpoint');
      if (!/^\/customer-dashboard\?result=[0-9a-f-]{36}$/i.test(checkpoint.path)) throw new Error('Invalid synthetic result checkpoint.');
      await page.context().addCookies(checkpoint.cookies);
      await page.goto(checkpoint.path);
      await testInfo.attach('actual-campaign-allocations', { body: JSON.stringify(await verifyCampaigns(page, page.url(), testInfo)), contentType: 'application/json' });
      return;
    }
    const { workspace, owner } = await registerSyntheticAccount(page);
    const fixtureNamespace = randomUUID();
    const flavor = governedMonitoring ? 'monitoring' : governedMoney ? 'monetary' : 'timing';
    const { files, rows } = cadenceFixture ? { rows: 0, files: [{ name: `synthetic-governed-${flavor}.csv`, mimeType: 'text/csv',
      buffer: Buffer.from(runSyntheticReview('fixture', fixtureNamespace, flavor).bytes) }] } : functional ? functionalFiles() : analyticalFiles(monetary);
    const cutoff = functional || cadenceFixture ? '2025-07-01' : '2025-05-01';
    await page.goto('/workspace');
    if (!monetary && !functional && !cadenceFixture) {
      await page.getByLabel('CSV or XLSX files').setInputFiles({
        name: 'invalid-columns.csv',
        mimeType: 'text/csv',
        buffer: Buffer.from('customer_id,event_id,event_date\ninvalid,event\n'),
      });
      const rejected = page.waitForResponse((response) => response.url().endsWith('/api/platform/uploads')
        && response.request().method() === 'POST');
      await page.getByRole('button', { name: 'Validate and stage' }).click();
      expect((await rejected).status()).toBe(422);
      await expect(page.getByRole('alert')).toContainText('inconsistent column counts');
      expect((await (await page.request.get('/api/platform/uploads')).json()).uploads).toEqual([]);
    }
    await page.getByLabel('CSV or XLSX files').setInputFiles(files);
    const staged = page.waitForResponse((response) => response.url().endsWith('/api/platform/uploads')
      && response.request().method() === 'POST');
    await page.getByRole('button', { name: 'Validate and stage' }).click();
    expect((await staged).status()).toBe(201);
    await page.goto('/advanced-analysis');
    for (const file of files) await page.getByRole('checkbox', { name: `Select ${file.name}` }).check();
    if (functional) {
      await page.getByRole('checkbox', { name: 'Segmentation and descriptive summaries' }).uncheck();
      await page.getByRole('checkbox', { name: 'Trajectories and functional analysis' }).check();
    }
    if (governed) {
      await page.getByRole('checkbox', { name: 'Segmentation and descriptive summaries' }).uncheck();
      await page.getByRole('checkbox', { name: 'Purchase Clock and purchase probability' }).check();
      await page.getByRole('checkbox', { name: 'Behavior change', exact: true }).check();
      if (governedMoney) {
        await page.getByRole('checkbox', { name: 'Conditional spending and revenue outputs', exact: true }).check();
        await page.getByRole('checkbox', { name: 'Retention planning', exact: true }).check();
      }
      if (governedExplanations) {
        await page.getByRole('checkbox', { name: 'Explainability', exact: true }).check();
        await page.getByRole('checkbox', { name: 'Reliability and drift', exact: true }).check();
      }
      if (governedCohorts || governedRetention) await page.getByRole('checkbox', { name: 'Stochastic retention and cohorts', exact: true }).check();
      if (governedRetention) await page.getByRole('checkbox', { name: 'Purchase-window and median-date outputs', exact: true }).check();
    }
    const created = page.waitForResponse((response) => response.url().endsWith('/api/platform/phase10/ingestions') && response.request().method() === 'POST');
    await page.getByRole('button', { name: 'Create analysis workflow' }).click();
    const workflow = await (await created).json();
    await page.getByRole('button', { name: 'Profile source files' }).click();
    const profiles = page.locator('.phase10-source-card');
    await expect(profiles).toHaveCount(files.length);
    for (const profile of await profiles.all()) {
      await profile.getByLabel('Customer identifier', { exact: true }).selectOption('customer_id');
      await profile.getByLabel('Transaction or event identifier', { exact: true }).selectOption('event_id');
      await profile.getByLabel('Event timestamp', { exact: true }).selectOption('event_date');
      if (cadenceFixture) {
        await profile.getByLabel('Purchase, return, or cancellation type', { exact: true }).selectOption('Type');
        await profile.getByLabel('Completed purchase label', { exact: true }).fill('purchase');
        await profile.getByLabel('Amount representation', { exact: true }).selectOption('none');
      } else {
        await profile.getByRole('checkbox', { name: /contains completed purchases only/ }).check();
      }
      await profile.getByRole('checkbox', { name: /workspace-scoped linkage key/ }).check();
      await profile.getByRole('checkbox', { name: /point-in-time availability time/ }).check();
      if (monetary) {
        await profile.getByLabel('Transaction or line amount', { exact: true }).selectOption(governedMoney ? 'Amount' : 'gross');
        await profile.getByLabel('Amount representation', { exact: true }).selectOption('event_total');
        await profile.getByLabel('Single confirmed currency (only if no currency field is mapped)', { exact: true }).fill('GBP');
        if (governedMoney) {
          await profile.getByRole('checkbox', { name: 'All relevant adjustment rows are represented.' }).check();
          await profile.getByRole('checkbox', { name: 'Cancellation amount handling is known.' }).check();
        }
      }
    }
    if (monetary && !governedMoney) {
      await page.getByRole('checkbox', { name: /files share compatible customer identifiers/ }).check();
    } else {
      await page.getByRole('checkbox', { name: /identifiers and transaction grain are compatible/ }).check();
    }
    if (monetary) await page.getByRole('checkbox', { name: /confirm the selected gross\/net amount basis/ }).check();
    if (monetary || functional || cadenceFixture) {
      await page.getByLabel('Observed start (UTC date)', { exact: true }).fill(cadenceFixture ? '2025-01-01' : '2025-04-01');
      await page.getByLabel('Observed end, exclusive (UTC date)', { exact: true }).fill(functional || cadenceFixture ? cutoff : '2025-05-02');
      await page.getByLabel('Boundary source', { exact: true }).selectOption('user_confirmed');
      await page.getByLabel('Timezone / boundary evidence', { exact: true }).fill('Synthetic observation fixture generated in UTC');
      if (governed) await page.getByLabel('Right censoring', { exact: true }).selectOption('known');
    }
    await page.getByRole('button', { name: 'Confirm mappings and reconcile' }).click();
    await page.getByLabel('Analysis cutoff date (00:00 UTC)', { exact: true }).fill(cutoff);
    if (functional || governed) await page.getByLabel('Comparable observation window (days)').fill(governed ? '28' : '14');
    if (governed) await page.getByLabel('Proposed horizon for Purchase Clock and purchase probability (days)').fill('7');
    if (governedMoney) await page.getByLabel('Proposed horizon for Conditional spending and revenue outputs (days)').fill('7');
    if (governedCohorts || governedRetention) await page.getByLabel('Proposed horizon for Stochastic retention and cohorts (days)').fill('7');
    if (governedRetention) await page.getByLabel('Proposed horizon for Purchase-window and median-date outputs (days)').fill('7');
    await page.getByRole('button', { name: 'Assess data sufficiency' }).click();
    const readyModules = page.getByRole('checkbox', { name: monetary || functional || governed
      ? 'Select this module for preparation' : 'Select and explicitly accept this fallback limitation' });
    await expect(readyModules).toHaveCount(governedRetention ? 4 : governedMoney || governedCohorts ? 3 : governed ? 2 : 1);
    for (const module of await readyModules.all()) await module.check();
    await page.getByRole('button', { name: monetary || functional || governed
      ? 'Prepare selected ready modules' : 'Accept selected limitations and prepare' }).click();
    await page.getByRole('button', { name: 'Prepare private dataset' }).click();

    await expect(page.getByRole('heading', { name: '5. Governed analysis execution' })).toBeVisible();
    await expect(page.getByText(/No forecast output is currently marked authorized/)).toBeVisible();
    if (!governed) await expect(page.getByLabel('Execution operation').locator('option')).toHaveText(['descriptive']);
    await expect(page.getByText(/explicitly authorize the independent TEST evaluation/)).toHaveCount(0);
    if (governed) {
      const reviewed = runSyntheticReview('review', fixtureNamespace, flavor, [owner, workspace, workflow.id]);
      await page.getByRole('button', { name: 'Refresh', exact: true }).click();
      if (governedCohorts) {
        const sections = page.getByRole('group', { name: 'Run sections' });
        await sections.getByRole('checkbox', { name: 'Timing and monetary forecasts' }).uncheck();
        await sections.getByRole('checkbox', { name: 'Cohort retention', exact: true }).check();
        await page.getByLabel('Execution operation').selectOption('descriptive');
        await page.getByLabel('Trusted evidence returned for this workflow').selectOption(reviewed.certificate);
      } else {
        const sections = page.getByRole('group', { name: 'Run sections' });
        if (governedMoney) await sections.getByRole('checkbox', { name: 'Retention planning', exact: true }).uncheck();
        if (governedRetention) await sections.getByRole('checkbox', { name: 'Cohort retention', exact: true }).uncheck();
        if (governedExplanations) {
          await sections.getByRole('checkbox', { name: 'Prediction explanations', exact: true }).uncheck();
          await sections.getByRole('checkbox', { name: 'Prediction reliability', exact: true }).uncheck();
        }
        await page.getByRole('checkbox', { name: 'Timing and monetary forecasts', exact: true }).check();
        await page.getByRole('checkbox', { name: /^Purchase probability/ }).check();
        await page.getByRole('checkbox', { name: /^Personalized Purchase Clock/ }).check();
        if (governedRetention) {
          for (const label of ['Stochastic retention', 'Conditional purchase window', 'Median purchase date']) {
            await page.getByRole('checkbox', { name: new RegExp(`^${label}\\s*· approved horizons`) }).check();
          }
          await selectOriginalHorizon(page);
        }
        if (governedMoney) {
          for (const label of ['Conditional horizon spending', 'Unconditional expected gross revenue', 'Next-order value']) {
            await page.getByRole('checkbox', { name: new RegExp(`^${label}`) }).check();
          }
        }
        await page.getByLabel('Execution operation').selectOption('develop');
        await page.getByLabel('Trusted evidence returned for this workflow').selectOption(reviewed.certificate);
        await page.getByLabel('Approved training horizon').selectOption('7');
        if (governedMoney) await page.getByLabel('Capability-approved model currency').selectOption('GBP');
        await page.getByRole('checkbox', { name: /I explicitly authorize the independent TEST/ }).check();
      }
    }
    if (monetary && !governedMoney) {
      await page.getByRole('checkbox', { name: /Include descriptive monetary summaries/ }).check();
    }
    if (functional) {
      await page.getByRole('checkbox', { name: 'Functional analysis', exact: true }).check();
      await page.getByLabel('Days per bin').fill('7');
      await page.getByLabel('Number of bins').fill('8');
    }
    if (lifecycle) {
      await page.getByRole('checkbox', { name: 'Customer lifecycle', exact: true }).check();
      await page.getByLabel('First lifecycle cutoff (UTC)').fill('2025-05-30');
      await page.getByLabel('Second lifecycle cutoff (UTC)').fill(cutoff);
    }
    await page.getByLabel('Run cutoff (00:00 UTC)', { exact: true }).fill(cutoff);
    const run = page.waitForResponse((response) => response.url().endsWith('/run') && response.request().method() === 'POST');
    await page.getByRole('button', { name: 'Run this approved analysis' }).click();
    expect((await run).status()).toBe(202);
    const resultLink = page.getByRole('link', { name: 'Open saved result', exact: true });
    await expect(resultLink).toBeVisible({ timeout: governed ? 420_000 : liveProvider ? 180_000 : 70_000 });
    const resultPath = await resultLink.getAttribute('href');
    expect(resultPath).toMatch(/^\/customer-dashboard\?result=[0-9a-f-]{36}$/i);
    const result = resultPath?.split('result=')[1] ?? '';
    if (lifecycle) {
      const response = await page.request.get(`/api/platform/phase10/results/${result}/sections/lifecycle`);
      expect(response.status()).toBe(200);
      const saved = await response.json();
      expect(saved.periods).toHaveLength(2);
      expect(saved.comparable_people_per_pair.some((count: number) => count > 0)).toBeTruthy();
      await resultLink.click();
      await page.getByRole('navigation', { name: 'Workspace navigation' }).getByRole('link', { name: 'Detailed Insights', exact: true }).click();
      const nav = page.getByRole('navigation', { name: 'Analysis section navigation' });
      await nav.getByRole('button', { name: /^Lifecycle movement/ }).click();
      await expect(page.getByRole('region', { name: 'Saved lifecycle states by cutoff' })).toBeVisible();
      await page.getByRole('button', { name: 'Load saved rows', exact: true }).click();
      await expect(page.getByRole('region', { name: 'Lifecycle transitions', exact: true })).toBeVisible();
      return;
    }
    if (governedCohorts) {
      await resultLink.click();
      await page.getByRole('navigation', { name: 'Workspace navigation' }).getByRole('link', { name: 'Detailed Insights', exact: true }).click();
      const nav = page.getByRole('navigation', { name: 'Analysis section navigation' });
      await nav.getByRole('button', { name: /^Repeat purchasing by cohort/ }).click();
      await page.getByRole('button', { name: 'Load saved rows', exact: true }).click();
      const heatmap = page.getByRole('region', { name: 'Cohort retention heatmap' });
      await expect(heatmap).toBeVisible();
      await expect(heatmap.getByRole('cell', { name: /members Mature$/ }).first()).toBeVisible();
      await expect(heatmap.getByRole('cell', { name: /^Unavailable .*members Immature$/ }).first()).toBeVisible();
      await expect(heatmap.getByRole('cell', { name: /active .* eligible of/ }).first()).toBeVisible();
      return;
    }
    if (governed) {
      const response = await page.request.get(`/api/platform/phase10/results/${result}`);
      expect(response.status()).toBe(200);
      const saved = await response.json();
      expect(saved.model_id).toMatch(/^[a-f0-9]{64}$/);
      const forecasts = saved.availability.filter(({ output }: { output: string }) => output === 'purchase_probability');
      const expected = governedMoney ? 530 : 72;
      expect(forecasts).toEqual(expect.arrayContaining([expect.objectContaining({ horizon_days: 7, delivered: expected, eligible: expected })]));
      if (governedMoney) expect(saved.availability).toEqual(expect.arrayContaining(['unconditional_revenue', 'conditional_spending', 'next_order'].map((output) =>
        expect.objectContaining({ output, horizon_days: 7, currency: 'GBP', delivered: expected }))));
      expect(saved.sections).toEqual(expect.arrayContaining([expect.objectContaining({ module: 'behavior' })]));
      await testInfo.attach('governed-synthetic-coverage', { body: JSON.stringify({ horizons: forecasts.map(({ horizon_days, delivered }: { horizon_days: number; delivered: number }) => ({ horizon_days, delivered })) }), contentType: 'application/json' });
      await resultLink.click();
      await page.getByRole('navigation', { name: 'Workspace navigation' }).getByRole('link', { name: 'Detailed Insights', exact: true }).click();
      await expect(page.getByRole('heading', { name: 'Detailed insights', exact: true })).toBeVisible();
      if (governedMoney) {
        if (controlledCheckpoint) syntheticCheckpoint('save-checkpoint', { path: resultPath, cookies: await page.context().cookies() });
        await testInfo.attach('actual-campaign-allocations', { body: JSON.stringify(await verifyCampaigns(page, page.url(), testInfo)), contentType: 'application/json' });
      } else if (governedRetention) {
        const requested = ['stochastic_retention', 'purchase_window', 'median_purchase_date'];
        const outcomes = saved.availability.filter((row: Record<string, unknown>) => requested.includes(String(row.output)) && row.horizon_days === 7);
        expect(outcomes).toHaveLength(3);
        expect(outcomes).toEqual(expect.arrayContaining([expect.objectContaining({ output: 'stochastic_retention', requested: 72, delivered: 72, horizon_days: 7 })]));
        const nav = page.getByRole('navigation', { name: 'Analysis section navigation' });
        await nav.getByRole('button', { name: /^Retention estimates/ }).click();
        await expect(page.getByRole('region', { name: 'Released retention estimates' })).toBeVisible();
        await testInfo.attach('saved-retention-and-conditional-dates', { body: JSON.stringify(outcomes), contentType: 'application/json' });
      } else if (governedExplanations) {
        if (controlledCheckpoint) syntheticCheckpoint('save-checkpoint', {
          path: resultPath, cookies: await page.context().cookies(), namespace: fixtureNamespace, owner, workspace, workflow: workflow.id,
        });
        await page.getByRole('button', { name: 'Apply filters' }).click();
        const firstCustomer = await page.getByRole('region', { name: 'Authorized customer directory' }).getByRole('button').first().innerText();
        await page.goto('/workspace');
        await page.goto('/advanced-analysis');
        await page.locator('button.phase10-workflow-choice').filter({ hasText: /completed/ }).click();
        const scopes = page.getByRole('group', { name: 'Run sections' });
        await scopes.getByRole('checkbox', { name: 'Timing and monetary forecasts' }).check();
        await scopes.getByRole('checkbox', { name: 'Prediction explanations' }).check();
        await scopes.getByRole('checkbox', { name: 'Prediction reliability' }).check();
        await page.getByRole('checkbox', { name: /^Purchase probability/ }).check();
        await page.getByLabel('Execution operation').selectOption('predict');
        const modelControl = page.getByLabel('Saved governed model');
        const modelOption = modelControl.getByRole('option', { name: /^This workflow/ });
        await expect(modelOption).toHaveCount(1);
        await modelControl.selectOption((await modelOption.getAttribute('value')) ?? '');
        await page.getByLabel('Customer IDs to explain, one per line').fill(firstCustomer);
        await page.getByLabel('Run cutoff (00:00 UTC)', { exact: true }).fill(cutoff);
        await selectOriginalHorizon(page);
        await page.getByRole('button', { name: 'Confirm exact prediction request' }).click();
        await expect(page.getByRole('button', { name: 'Exact request confirmed' })).toBeVisible();
        const details = await submitAndOpenSavedResult(page, result);
        const reliability = await page.request.get(`/api/platform/phase10/results/${details}/sections/reliability`);
        expect(reliability.status()).toBe(200);
        const savedReliability = await reliability.json();
        expect(savedReliability.horizons).toEqual(expect.arrayContaining([expect.objectContaining({ days: 7, score: expect.objectContaining({ brier: expect.any(Number) }) })]));
        await resultLink.click();
        await page.getByRole('navigation', { name: 'Workspace navigation' }).getByRole('link', { name: 'Detailed Insights', exact: true }).click();
        const nav = page.getByRole('navigation', { name: 'Analysis section navigation' });
        await nav.getByRole('button', { name: /^Forecast reliability/ }).click();
        await expect(page.getByRole('region', { name: 'Reliability by forecast horizon' })).toBeVisible();
        if (governedMonitoring) {
          const changes = await verifyFrozenMonitoring(page, fixtureNamespace, owner, workspace, details);
          await testInfo.attach('actual-monitoring-changes', { body: JSON.stringify(changes), contentType: 'application/json' });
          return;
        }
        await nav.getByRole('button', { name: /^Customer profiles/ }).click();
        await page.getByLabel('Customer ID', { exact: true }).fill(firstCustomer);
        await page.getByRole('button', { name: 'Apply filters' }).click();
        await page.getByRole('region', { name: 'Authorized customer directory' }).getByRole('button', { name: firstCustomer, exact: true }).click();
        await expect(page.getByRole('region', { name: 'Saved model contributions' })).toBeVisible();
      } else {
        await page.getByRole('button', { name: 'Apply filters' }).click();
        const directory = page.getByRole('region', { name: 'Authorized customer directory' });
        for (let index = 0; index < 2; index += 1) {
          const customer = directory.getByRole('button').nth(index);
          const selected = await customer.innerText();
          await customer.click();
          const detail = page.locator('.ci-customer-detail');
          await expect(detail.getByText(`Customer key ${selected}`, { exact: false })).toBeVisible();
          const clock = detail.getByRole('region', { name: 'Customer purchase clock' });
          await expect(clock.locator('path.recharts-line-curve')).toHaveCount(2);
          await expect(clock.getByRole('heading', { name: '4-day forecast' })).toBeVisible();
          await expect(clock.getByRole('heading', { name: '7-day forecast' })).toBeVisible();
        }
      }
      return;
    }
    if (functional) {
      const response = await page.request.get(`/api/platform/phase10/results/${result}/sections/functional`);
      expect(response.status()).toBe(200);
      const evidence = await response.json();
      expect(evidence).toMatchObject({ population: 72, eligible: 72, unassigned_count: 0,
        fitted_evidence: { training_customers: 72, excluded_training_customers: 0, grid: { bins: 8, bin_days: 7 } } });
      expect(evidence.representative_curves).toHaveLength(3);
      await resultLink.click();
      await page.getByRole('navigation', { name: 'Workspace navigation' }).getByRole('link', { name: 'Detailed Insights', exact: true }).click();
      const nav = page.getByRole('navigation', { name: 'Analysis section navigation' });
      await nav.getByRole('button', { name: /^Customer pattern analysis/ }).click();
      const mean = page.getByRole('figure', { name: 'Fitted mean function' });
      await expect(mean.locator('path.recharts-line-curve')).toHaveAttribute('d', /M/);
      await mean.getByText('View plotted values').click();
      const actual = await mean.getByRole('row').allTextContents();
      expect(actual.slice(1)).toEqual(evidence.fitted_evidence.mean_curve.map((value: number, index: number) => `${7 * (index - 7)}${value}`));
      await page.screenshot({ path: testInfo.outputPath('functional-desktop.png'), fullPage: true });
      await page.setViewportSize({ width: 390, height: 844 });
      await nav.getByRole('button', { name: /^Customer trajectory groups/ }).click();
      await expect(page.getByRole('figure', { name: /Reconstructed representative curve/ })).toHaveCount(3);
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
      const accessibility = await new AxeBuilder({ page }).analyze();
      expect(accessibility.violations.filter(({ impact }) => impact === 'serious' || impact === 'critical')).toEqual([]);
      await page.screenshot({ path: testInfo.outputPath('functional-mobile.png'), fullPage: true });
      await nav.getByRole('button', { name: /^Customer profiles/ }).click();
      await page.getByRole('button', { name: 'Apply filters' }).click();
      await page.getByRole('region', { name: 'Authorized customer directory' }).getByRole('button').first().click();
      const customer = page.locator('.ci-customer-detail');
      await expect(customer.getByRole('heading', { name: 'Purchase trajectory', exact: true })).toBeVisible();
      const observed = customer.getByRole('region', { name: 'Purchase counts and observation coverage' });
      await expect(observed.getByRole('row')).toHaveCount(9);
      await expect(customer.getByRole('figure', { name: 'Reconstructed customer trajectory' }).locator('path.recharts-line-curve')).toHaveAttribute('d', /M/);
      return;
    }
    const statisticsPath = `/api/platform/phase10/results/${result}/sections/statistics`;
    const statistics = await page.request.get(statisticsPath);
    expect(statistics.status()).toBe(200);
    const payload = await statistics.json();
    expect(payload).toMatchObject({ customers: 24, verified_purchases: rows });
    await testInfo.attach('synthetic-result-scope', {
      body: JSON.stringify({ workspace, owner, result, customers: payload.customers, rows }),
      contentType: 'application/json',
    });
    if (monetary) {
      expect(payload.monetary).toHaveLength(1);
      expect(payload.monetary[0]).toMatchObject({ currency: 'GBP', known_orders: rows });
      expect(Number(payload.monetary[0].gross_known)).toBe(rows * 10);
      return;
    }
    expect(payload.monetary).toEqual([]);
    await verifySavedDashboard(page, result);

    const foreignAccount = await browser.newPage({ baseURL: new URL(page.url()).origin });
    try {
      await registerSyntheticAccount(foreignAccount);
      expect((await foreignAccount.request.get(statisticsPath)).status()).toBe(404);
    } finally {
      await foreignAccount.close();
    }

    await page.goto('/settings');
    await expect(page.getByText('Personal workspace', { exact: true })).toBeVisible();
    const alternate = 'Isolated second workspace';
    await page.getByLabel('Create workspace').fill(alternate);
    await page.getByRole('button', { name: 'Create', exact: true }).click();
    await expect(page.locator('.hosted-row').filter({ hasText: alternate })).toContainText('owner \u00b7 active');
    expect((await page.request.get(statisticsPath)).status()).toBe(404);
  });
}

test('the recovery code is single use and account deletion ends private access', async ({ page }) => {
  const { username, recoveryCode } = await registerSyntheticAccount(page);
  const replacement = 'Platform-Recovery-E2E-2026!';
  const updated = 'Platform-Updated-E2E-2026!';
  const signOut = async () => {
    await page.getByRole('navigation', { name: 'Workspace navigation' }).getByRole('button', { name: 'Sign out', exact: true }).click();
    await expect(page.getByRole('heading', { name: 'Sign in to your workspace' })).toBeVisible();
  };
  const recover = async (password: string) => {
    await page.getByRole('link', { name: 'Recover access' }).click();
    await page.getByLabel('Username', { exact: true }).fill(username);
    await page.getByLabel('Recovery code', { exact: true }).fill(recoveryCode);
    await page.getByLabel('New password', { exact: true }).fill(password);
    await page.getByLabel('Confirm password', { exact: true }).fill(password);
    const pending = page.waitForResponse((response) => response.url().endsWith('/api/platform/auth/recover')
      && response.request().method() === 'POST');
    await page.getByRole('button', { name: 'Recover account' }).click();
    return pending;
  };
  const signIn = async (password: string) => {
    await page.getByLabel('Username', { exact: true }).fill(username);
    await page.getByLabel('Password', { exact: true }).fill(password);
    await page.getByRole('button', { name: 'Sign in', exact: true }).click();
    await expect(page.getByLabel(`Signed in as ${username}`)).toBeVisible();
  };

  await signOut();
  expect((await recover(replacement)).status()).toBe(200);
  await expect(page.locator('.recovery-code')).toHaveCount(10);
  await page.getByLabel('I have saved these codes securely').check();
  await page.getByRole('button', { name: 'Continue to workspace' }).click();
  await expect(page.getByLabel(`Signed in as ${username}`)).toBeVisible();
  await signOut();
  expect((await recover(updated)).status()).toBe(400);
  await page.getByRole('link', { name: 'Sign in', exact: true }).click();
  await signIn(replacement);

  await page.getByRole('link', { name: 'Account', exact: true }).click();
  const change = page.locator('section.hosted-panel').filter({ has: page.getByRole('heading', { name: 'Change password' }) });
  await change.getByLabel('Current password', { exact: true }).fill(replacement);
  await change.getByLabel('New password', { exact: true }).fill(updated);
  await change.getByLabel('Confirm new password', { exact: true }).fill(updated);
  await change.getByRole('button', { name: 'Update password' }).click();
  await expect(page.getByText('Password updated.')).toBeVisible();
  await signOut();
  await signIn(updated);

  await page.getByRole('link', { name: 'Account', exact: true }).click();
  const removal = page.locator('section.hosted-panel').filter({ has: page.getByRole('heading', { name: 'Sessions and account' }) });
  await removal.getByLabel('Current password').fill(updated);
  await removal.getByLabel('Type DELETE to confirm account removal').fill('DELETE');
  const deleting = page.waitForResponse((response) => response.url().endsWith('/api/platform/auth/account/delete')
    && response.request().method() === 'POST');
  await removal.getByRole('button', { name: 'Delete account' }).click();
  expect((await deleting).status()).toBe(204);
  await expect(page.getByRole('heading', { name: 'Sign in to your workspace' })).toBeVisible();
  expect((await page.request.get('/api/platform/workspaces')).status()).toBe(401);
  await page.goto('/research');
  await expect(page.getByText(/Public research demo/)).toBeVisible();
  await expect(page.getByLabel(`Signed in as ${username}`)).toHaveCount(0);
});
