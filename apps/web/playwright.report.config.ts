import { defineConfig } from '@playwright/test';

export default defineConfig({
  testDir: './tests/reports',
  outputDir: '../../test-results/capture/report-checks',
  forbidOnly: true,
  reporter: 'list',
  use: { browserName: 'chromium', offline: true },
  projects: [
    { name: 'desktop', use: { viewport: { width: 1440, height: 900 } } },
    { name: 'phone', use: { viewport: { width: 390, height: 844 } } },
  ],
});
