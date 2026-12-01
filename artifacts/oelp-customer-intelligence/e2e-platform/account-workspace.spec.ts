import AxeBuilder from '@axe-core/playwright';
import { randomUUID } from 'node:crypto';
import { expect, test, type Page, type Response } from '@playwright/test';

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

  await page.goto('/upload');
  await expect(page.getByRole('heading', { name: 'Upload data', exact: true })).toBeVisible();
  await expect(page.getByText('Requested analytical modules', { exact: true })).toHaveCount(0);
  await page.goto('/workspace');
  await expect(page.getByRole('heading', { name: 'Uploads, jobs, results.' })).toBeVisible();
  await page.goto('/advanced-results');
  await expect(page).toHaveURL(/\/$/);
  const navigation = page.getByRole('navigation', { name: 'Workspace navigation' });
  await expect(navigation.getByRole('link')).toHaveText([
    'Dashboard', 'Customer Segmentation', 'Customer Growth', 'Retention Intelligence',
    'Personalized Purchase Clock', 'Forecasts & Model Health', 'Business Action Centre', 'Dataset Folders',
  ]);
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
  const desktop = page.viewportSize();
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(391);
  const violations = (await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa']).analyze()).violations;
  expect(violations.filter(({ impact }) => impact === 'serious' || impact === 'critical').map(({ id }) => id)).toEqual([]);
  if (desktop) await page.setViewportSize(desktop);
  await expect(page.getByText(/At least \d+ days of purchase history/)).toBeVisible();
  const prior = new URL(page.url()).searchParams.get('result');
  const summary = await page.request.get(`/api/platform/phase10/results/${prior}`);
  expect(summary.status()).toBe(200);
  const { sections } = await summary.json();
  for (const module of ['behavior', 'trajectories', 'functional', 'lifecycle']) {
    expect(sections).toContainEqual(expect.objectContaining({ module, state: 'NOT_REQUESTED' }));
  }
  const pending = page.waitForResponse((response) => response.url().endsWith('/reanalyze') && response.request().method() === 'POST');
  await page.getByRole('button', { name: 'Re-analyze Dataset' }).click();
  expect((await pending).status()).toBe(202);
  await page.waitForURL((url) => url.pathname === '/customer-dashboard' && url.searchParams.get('result') !== prior);
  expect((await page.request.get(`/api/platform/phase10/results/${prior}/sections/statistics`)).status()).toBe(200);
});

test('the recovery code is single use and account deletion ends private access', async ({ page }) => {
  const { username, recoveryCode } = await registerSyntheticAccount(page);
  const replacement = 'Platform-Recovery-E2E-2026!';
  const updated = 'Platform-Updated-E2E-2026!';
  const signOut = async () => {
    await page.getByRole('complementary').getByRole('button', { name: 'Sign out', exact: true }).click();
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
