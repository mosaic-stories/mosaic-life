import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { expect, test } from '@playwright/test';

test('review offline capture evidence', async ({ page }) => {
  const dir = resolve('../../test-results/capture');
  const data = JSON.parse(readFileSync(resolve(dir, 'report.json'), 'utf8'));
  const requests: string[] = [];
  page.on('request', (r) => requests.push(r.url()));
  const url = pathToFileURL(resolve(dir, 'report.html')).href;
  await page.goto(url);
  await expect(page.locator('footer code')).toHaveText(data.revision);
  await expect(page.locator('.panel strong').first()).toHaveText(
    `${data.counts.passed ?? 0} / ${data.scenarios.length}`,
  );
  await expect(page.locator('script, iframe, img, [onclick]')).toHaveCount(0);
  const rows = page.locator('details');
  await expect(rows).toHaveCount(data.scenarios.length);
  const first = rows.first().locator('summary');
  await first.focus();
  const expanded = await rows.first().evaluate((el) => el.hasAttribute('open'));
  await page.keyboard.press('Enter');
  expect(await rows.first().evaluate((el) => el.hasAttribute('open'))).toBe(!expanded);

  await rows.evaluateAll((items) => items.forEach((el) => el.setAttribute('open', '')));
  for (const [i, item] of data.scenarios.entries()) {
    const row = rows.nth(i);
    await expect(row.locator('summary')).toContainText(item.scenario);
    await expect(row.locator('summary span')).toHaveText(item.status);
    expect(await row.locator('code').allTextContents()).toEqual(Object.keys(item.tests));
    await expect(row.locator('p span')).toHaveText(
      Object.values<{ status: string }>(item.tests).map((check) => check.status),
    );
  }
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
    page.viewportSize()!.width,
  );
  expect(requests).toEqual([url]);
});
