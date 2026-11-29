import { defineConfig } from '@playwright/test';

const baseURL = process.env.OELP_BASE_URL ?? 'http://127.0.0.1:5010';
const liveProvider = process.env.OELP_BROWSER_LIVE_PROVIDER === '1';

if (liveProvider && (new URL(baseURL).hostname !== '127.0.0.1'
    || process.env.PLATFORM_TEST_DATABASE === '1' || process.env.CI)) {
  throw new Error('Live provider acceptance uses an existing, non-CI loopback runtime.');
}

export default defineConfig({
  testDir: './e2e-platform',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: liveProvider ? 420_000 : 60_000,
  expect: { timeout: liveProvider ? 45_000 : 15_000 },
  reporter: 'list',
  use: {
    baseURL,
    browserName: 'chromium',
    headless: true,
    viewport: { width: 1366, height: 768 },
    screenshot: 'off',
    trace: 'off',
    video: 'off',
  },
  webServer: liveProvider ? undefined : {
    command: 'bash ../../scripts/run-oelp-hosted-web.sh',
    url: baseURL,
    reuseExistingServer: !process.env.CI,
    timeout: 180_000,
    stdout: 'pipe',
    stderr: 'pipe',
  },
});
