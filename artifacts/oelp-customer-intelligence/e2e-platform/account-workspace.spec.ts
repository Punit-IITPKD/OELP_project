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
  await page.getByLabel('Create workspace').fill('Secondary private workspace');
  await page.getByRole('button', { name: 'Create', exact: true }).click();
  await expect(page.getByText('Secondary private workspace', { exact: true })).toBeVisible();
});
