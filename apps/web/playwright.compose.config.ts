import { defineConfig } from '@playwright/test';

const { CAPTURE_URL, CAPTURE_DIR, CAPTURE_RESULTS } = process.env;
if (!CAPTURE_URL || !/^http:\/\/127\.0\.0\.1:\d+$/.test(CAPTURE_URL) || !CAPTURE_DIR || !CAPTURE_RESULTS) {
  throw new Error('Run the capture journey through the isolated Compose runner');
}

export default defineConfig({
  testDir: './tests/journeys',
  outputDir: `${CAPTURE_DIR}/playwright`,
  forbidOnly: true,
  workers: 1,
  retries: 0,
  timeout: 90_000,
  expect: { timeout: 15_000 },
  reporter: [['list'], ['json', { outputFile: CAPTURE_RESULTS }]],
  use: { baseURL: CAPTURE_URL, browserName: 'chromium', trace: 'off', video: 'off', screenshot: 'off' },
  projects: [
    { name: 'desktop', use: { viewport: { width: 1440, height: 900 } } },
    { name: 'phone', use: { viewport: { width: 390, height: 844 } } },
  ],
});
