import { expect, test } from '@playwright/test';

test('a user can register, save recovery codes, and manage a private workspace', async ({ page }) => {
  const username = `e2e-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`;
  const password = 'Platform-E2E-Password-2026!';

  await page.goto('/register');
  await expect(page.getByRole('heading', { name: 'Create a controlled account' })).toBeVisible();
  await page.getByLabel('Username', { exact: true }).fill(username);
  await page.getByLabel('Password', { exact: true }).fill(password);
  await page.getByLabel('Confirm password', { exact: true }).fill(password);
  await page.getByRole('button', { name: 'Create account' }).click();

  await expect(page.getByRole('heading', { name: 'Recovery codes', exact: true })).toBeVisible();
  await expect(page.locator('.recovery-code')).toHaveCount(10);
  await page.getByLabel('I have saved these codes securely').check();
  await page.getByRole('button', { name: 'Continue to workspace' }).click();

  await expect(page.getByText(`SIGNED IN AS ${username}`)).toBeVisible();
  await expect(page.getByRole('heading', { name: 'A clear view of your records.' })).toBeVisible();

  await page.getByRole('link', { name: 'Workspace', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Uploads, jobs, results.' })).toBeVisible();
  await expect(page.getByText(/supports descriptive statistics and segmentation only/i)).toBeVisible();

  await page.getByRole('link', { name: 'Settings', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Your private workspaces.' })).toBeVisible();
  // Do not mistake the in-flight initial list request for the post-create
  // refresh; the workspace screen is ready only after its current list renders.
  await expect(page.getByText('Personal workspace', { exact: true })).toBeVisible();
  const workspaceName = 'Secondary private workspace';
  await page.getByLabel('Create workspace').fill(workspaceName);
  const createResponsePromise = page.waitForResponse((response) =>
    response.url().endsWith('/api/platform/workspaces') && response.request().method() === 'POST'
  );
  const workspaceListPromise = page.waitForResponse((response) =>
    response.url().endsWith('/api/platform/workspaces') && response.request().method() === 'GET'
  );
  const sessionPromise = page.waitForResponse((response) =>
    response.url().endsWith('/api/platform/auth/session') && response.request().method() === 'GET'
  );
  await page.getByRole('button', { name: 'Create', exact: true }).click();
  const [createResponse, workspaceListResponse, sessionResponse] = await Promise.all([
    createResponsePromise,
    workspaceListPromise,
    sessionPromise,
  ]);
  expect(createResponse.status()).toBe(201);
  expect(workspaceListResponse.status()).toBe(200);
  expect(sessionResponse.status()).toBe(200);

  const createdWorkspace = await createResponse.json();
  const workspaceList = await workspaceListResponse.json();
  const session = await sessionResponse.json();
  expect(createdWorkspace).toMatchObject({ name: workspaceName, role: 'owner' });
  expect(workspaceList.workspaces).toEqual(expect.arrayContaining([
    expect.objectContaining({ id: createdWorkspace.id, name: workspaceName }),
  ]));
  expect(session.active_workspace_id).toBe(createdWorkspace.id);
  await expect(page.getByText(workspaceName, { exact: true })).toBeVisible();
});
