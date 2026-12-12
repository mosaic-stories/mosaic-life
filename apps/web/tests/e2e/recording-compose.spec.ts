import { test, expect } from '@playwright/test';
import { readFileSync } from 'node:fs';

// Optional integration test for a dedicated Compose stack with a synthetic
// advocate session and a multipart audio fixture. It creates private drafts.
const session = process.env.RECORDING_TEST_SESSION;
const audio = process.env.RECORDING_TEST_FILE;
test.skip(!session || !audio, 'Requires a local test account and generated audio');

for (const mode of ['offline', 'reload']) {
  test(`recording resumes after ${mode}`, async ({ page, context, baseURL }) => {
    test.setTimeout(420000);
    if (!session || !audio || !baseURL) throw new Error('Missing fixture');
    expect(['localhost', '127.0.0.1', '[::1]']).toContain(new URL(baseURL).hostname);
    const { name, value, legacy } = JSON.parse(readFileSync(session, 'utf8'));
    await context.addCookies([{ name, value, url: baseURL, httpOnly: true }]);
    const address = `/legacy/${legacy}/capture/recording?upload`;
    const choose = async () => {
      await page.getByLabel(/Everyone whose voice/).check({ timeout: 15000 });
      await page.locator('input[type=file]').setInputFiles(audio);
      await page.getByRole('button', { name: 'Keep', exact: true }).click();
    };
    const parts: string[] = [];
    const progress: number[] = [];
    page.on('response', async (response) => {
      const path = new URL(response.url()).pathname;
      if (response.ok() && response.request().method() === 'PUT' && path.includes('/.uploads/')) {
        parts.push(path);
      }
      if (response.ok() && response.request().method() === 'GET' && path.endsWith('/upload')) {
        progress.push((await response.json()).received.length);
      }
    });
    await page.goto(address);
    const first = page.waitForResponse((r) => r.url().includes('/.uploads/') && r.ok(), {
      timeout: 20000,
    });
    await choose();
    await first;
    if (mode === 'offline') {
      await context.setOffline(true);
      await page.waitForTimeout(30000);
      await context.setOffline(false);
    } else {
      await page.reload();
      await choose();
      await expect.poll(() => progress[0]).toBeGreaterThan(0);
    }
    await expect(page).toHaveURL(/\/story\/[^/]+\/edit$/, { timeout: 360000 });
    const player = page.getByLabel('Listen to the recording');
    await expect(player).toBeVisible();
    const line = page
      .getByRole('region', { name: 'Recording', exact: true })
      .getByRole('button')
      .last();
    await expect(line).toBeVisible();
    await line.click();
    await expect
      .poll(() => player.evaluate((a: HTMLAudioElement) => a.currentTime))
      .toBeGreaterThan(5300);
    expect(new Set(parts).size).toBe(parts.length);
    console.log(mode, 'received parts', parts.length, 'already stored on resume', progress);
  });
}

const microphone = process.env.RECORDING_TEST_MIC;

test.describe('two-voice microphone fixture', () => {
  test.skip(!microphone, 'Requires a two-voice WAV fixture');

  test('records in Chromium and seeks through the saved transcript', async ({
    page,
    context,
    baseURL,
  }) => {
    test.setTimeout(360000);
    if (!session || !baseURL) throw new Error('Missing fixture');
    expect(['localhost', '127.0.0.1', '[::1]']).toContain(new URL(baseURL).hostname);
    const { name, value, legacy } = JSON.parse(readFileSync(session, 'utf8'));
    await context.addCookies([{ name, value, url: baseURL, httpOnly: true }]);
    // Feed a real MediaStream into Chromium's MediaRecorder without device access.
    await page.addInitScript(
      (encoded: string) => {
        Object.defineProperty(navigator.mediaDevices, 'getUserMedia', {
          value: async () => {
            const ctx = new AudioContext();
            const destination = ctx.createMediaStreamDestination();
            const source = ctx.createBufferSource();
            source.buffer = await ctx.decodeAudioData(
              Uint8Array.from(atob(encoded), (c) => c.charCodeAt(0)).buffer,
            );
            source.loop = true;
            source.connect(destination);
            await ctx.resume();
            source.start();
            return destination.stream;
          },
        });
      },
      readFileSync(microphone!, 'base64'),
    );
    await page.goto(`/legacy/${legacy}/capture/recording`);
    await page.getByLabel(/Everyone whose voice/).check();
    await page.getByRole('button', { name: 'Start recording' }).click();
    await expect(page.getByRole('button', { name: 'Pause' })).toBeVisible({ timeout: 20000 });
    await page.waitForTimeout(120000);
    await page.getByRole('button', { name: 'Stop' }).click();
    await page.getByRole('button', { name: 'Keep', exact: true }).click();
    await expect(page).toHaveURL(/\/story\/[^/]+\/edit$/, { timeout: 180000 });
    const player = page.getByLabel('Listen to the recording');
    await expect(player).toBeVisible();
    const lines = page.getByRole('region', { name: 'Recording', exact: true }).getByRole('button');
    await lines.last().click();
    await expect
      .poll(() => player.evaluate((a: HTMLAudioElement) => a.currentTime))
      .toBeGreaterThan(60);
    console.log('Timed lines', await lines.count());
  });
});
