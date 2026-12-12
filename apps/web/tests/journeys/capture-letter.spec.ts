import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { expect, test, type BrowserContext, type Locator, type Page } from '@playwright/test';
import { worldPaths } from '../../src/sdk/world/testing';

interface Member {
  id: string;
  name: string;
  value: string;
}

interface Scene {
  legacyId: string;
  controlId: string;
  author: Member;
  observer: Member;
}

async function signIn(context: BrowserContext, url: string, member: Member) {
  const { name, value, id } = member;
  await context.addCookies([{ url, name, value, httpOnly: true, sameSite: 'Lax' }]);
  const me = await context.request.get(`${url}/api/me`);
  expect(me.status()).toBe(200);
  expect((await me.json()).id).toBe(id);
}

async function fitsScreen(page: Page) {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
  expect(overflow, 'horizontal overflow in pixels').toBeLessThanOrEqual(0);
}

async function bounds(locator: Locator) {
  return locator.evaluate((element) => {
    const { left, right, top, bottom } = element.getBoundingClientRect();
    return { left, right, top, bottom };
  });
}

test('capture a three-page letter', async ({ browser, context, page, baseURL }, info) => {
  const dir = process.env.CAPTURE_DIR!;
  const fixture = (file: string) => readFileSync(join(dir, file), 'utf8');
  const scene: Scene = JSON.parse(fixture(`${info.project.name}.json`));
  const { pages, paragraphs }: { pages: string[]; paragraphs: string[] } = JSON.parse(fixture('letter.json'));
  const files = [1, 2, 3].map((i) => join(dir, `page-${i}.png`));
  const { legacyId, author, observer, controlId } = scene;
  expect(pages).toHaveLength(3);
  expect(author.id).not.toBe(observer.id);
  expect((await context.request.get('/api/me')).status()).toBe(401);
  await signIn(context, baseURL!, author);

  await page.goto(`/legacy/${legacyId}`);
  // At phone width the menu trigger hides its text and shows a plus icon.
  await page.locator('button[aria-haspopup="menu"]').filter({ hasText: 'Add Story' }).click();
  await page.getByRole('menuitem', { name: 'Add a letter or page' }).click();
  await page.getByLabel('Choose page pictures').setInputFiles(files);
  await page.getByRole('radio', { name: 'Me', exact: true }).check();

  const submit = page.getByRole('button', { name: 'Read these pages' });
  await expect(submit).toBeEnabled();
  const captures = worldPaths.captures.replace('{legacy_id}', legacyId);
  // Report a refused upload directly instead of timing out waiting for a draft.
  const uploadFailed = page
    .waitForResponse((r) => r.request().method() === 'PUT' && !r.ok())
    .then((r) => {
      throw new Error(`Page upload failed with HTTP ${r.status()}`);
    });
  const start = performance.now();
  const submitted = Promise.all([
    page.waitForResponse((r) => r.request().method() === 'POST' && new URL(r.url()).pathname === captures),
    page.waitForResponse(async (r) => {
      if (!new URL(r.url()).pathname.startsWith(`${captures}/`) || !r.ok()) return false;
      return ['ready', 'waiting', 'failed'].includes((await r.json()).status);
    }, { timeout: 45_000 }),
    page
      .waitForEvent('framenavigated', (frame) =>
        frame === page.mainFrame() && frame.url().includes('/capture/'))
      .then((frame) => frame.url()),
    submit.click(),
  ]);
  const [created, ready, progressURL] = await Promise.race([uploadFailed, submitted]);
  expect(created.status()).toBe(202);
  const capture = await created.json();
  const draft = await ready.json();
  expect(progressURL).toBe(`${baseURL}/legacy/${legacyId}/capture/${capture.id}`);
  expect(capture.status).toBe('pending');
  expect(capture.pages).toHaveLength(3);
  expect(draft.status).toBe('ready');
  expect(draft.id).toBe(capture.id);
  expect(draft.story_id).toBeTruthy();
  await expect(page).toHaveURL(`/legacy/${legacyId}/story/${draft.story_id}/edit`);
  const editor = page.locator('.story-editor [contenteditable="true"]');
  await expect(editor).toBeEditable();
  await expect.poll(() => editor.locator(':scope > *').allTextContents()).toEqual(paragraphs);
  const draftMs = Math.round(performance.now() - start);
  info.annotations.push({ type: 'draft_ms', description: String(draftMs) });

  const sources = page.getByRole('region', { name: 'Source pages' });
  const items = sources.getByTestId('source-item');
  const phone = info.project.name === 'phone';
  if (phone) {
    const show = page.getByRole('button', { name: 'Show the pages' });
    await expect(show).toHaveAttribute('aria-expanded', 'false');
    await expect(sources).toBeHidden();
    await fitsScreen(page);
    await show.click();
    await expect(show).toHaveAttribute('aria-expanded', 'true');
  }
  await expect(items).toHaveCount(3);
  const panel = await bounds(sources);
  const text = await bounds(editor);
  if (phone) {
    expect(panel.bottom).toBeLessThanOrEqual(text.top);
    await fitsScreen(page);
  } else {
    expect(panel.right).toBeLessThanOrEqual(text.left);
    expect(panel.top).toBeLessThan(text.bottom);
    expect(panel.bottom).toBeGreaterThan(text.top);
  }

  for (const [i, file] of files.entries()) {
    const item = items.nth(i);
    const image = item.getByRole('img', { name: `Page ${i + 1}` });
    await image.scrollIntoViewIfNeeded();
    // Each PNG has a distinct width, stored in its IHDR chunk.
    await expect(image).toHaveJSProperty('naturalWidth', readFileSync(file).readUInt32BE(16));
    const toggle = item.getByRole('button', { name: 'Read the transcription' });
    const transcript = item.getByTestId('transcription-text');
    await toggle.click();
    await expect(toggle).toHaveAttribute('aria-expanded', 'true');
    await expect(transcript).toBeVisible();
    expect(await transcript.textContent()).toBe(pages[i]);
    if (phone) await fitsScreen(page);
    await toggle.click();
    await expect(toggle).toHaveAttribute('aria-expanded', 'false');
    await expect(transcript).toBeHidden();
  }

  const second = await browser.newContext();
  try {
    await signIn(second, baseURL!, observer);
    const listed = await second.request.get(`${baseURL}/api/stories/`, { params: { legacy_id: legacyId } });
    expect(listed.status()).toBe(200);
    const ids = (await listed.json()).map((story: { id: string }) => story.id);
    expect(ids).toContain(controlId);
    expect(ids).not.toContain(draft.story_id);
  } finally {
    await second.close();
  }
});
