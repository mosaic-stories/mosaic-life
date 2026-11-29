import { test, expect, type Page } from '@playwright/test';

const path = '/legacy/legacy-1/story/story-1/evolve';
const opening = { id: 'opening-1', conversation_id: 'conv-1', role: 'assistant', content: 'What stands out about this memory?', created_at: '2026-11-29T00:00:00Z' };

async function setup(page: Page, existing = false, summary = false) {
  let messages = existing ? [opening] : [];
  let starts = 0;
  let seeds = 0;
  let fail = false;
  const session = { id: 'session-1', story_id: 'story-1', conversation_id: 'conv-1', persona_id: 'biographer', phase: 'elicitation' };
  let active = existing;
  await page.route((url) => url.pathname.startsWith('/api/'), (route) => route.fulfill({ json: [] }));
  await page.route('**/api/me', (route) => route.fulfill({ json: { id: 'user-1', name: 'Maya', email: 'maya@example.com' } }));
  await page.route('**/api/auth/providers', (route) => route.fulfill({ json: { active: 'google', providers: ['google'] } }));
  await page.route('**/api/ai/personas', (route) => route.fulfill({ json: [
    { id: 'biographer', name: 'Biographer', icon: 'BookOpen' }, { id: 'friend', name: 'Friend', icon: 'Heart' },
  ] }));
  await page.route('**/api/stories/story-1', (route) => route.fulfill({ json: {
    id: 'story-1', title: 'A memory', content: 'We walked by the river.', author_id: 'user-1',
    status: 'published', visibility: 'personal', legacies: [{ legacy_id: 'legacy-1', legacy_name: 'Alex' }],
    source_conversation_id: summary ? 'source-1' : null,
  } }));
  await page.route('**/api/stories/story-1/context', (route) => route.fulfill({ json: null }));
  await page.route('**/api/stories/story-1/evolution/active', (route) => route.fulfill(active ? { json: session } : { status: 404, json: { detail: 'No active session' } }));
  await page.route('**/api/stories/story-1/evolution', async (route) => {
    starts++; active = true;
    await route.fulfill({ status: 201, json: session });
  });
  await page.route('**/api/ai/conversations/conv-1/messages**', async (route) => {
    if (route.request().method() === 'POST') {
      const content = route.request().postDataJSON().content;
      messages = [...messages, { ...opening, id: 'user-1', role: 'user', content },
        { ...opening, id: 'reply-1', content: 'Let’s explore that memory.' }];
      await route.fulfill({ contentType: 'text/event-stream', body: 'data: {"type":"chunk","content":"Let’s explore that memory."}\n\ndata: {"type":"done","message_id":"reply-1"}\n\n' });
      return;
    }
    await route.fulfill({ json: { messages } });
  });
  await page.route('**/api/ai/conversations/conv-1/seed?**', async (route) => {
    seeds++;
    if (fail) { fail = false; await route.fulfill({ status: 503, json: { detail: 'Try again shortly' } }); return; }
    // A visible loading interval also catches null-to-ID remount regressions.
    await new Promise((resolve) => setTimeout(resolve, 250));
    messages = [...messages, opening];
    await route.fulfill({ contentType: 'text/event-stream', body: 'data: {"type":"done","message_id":"opening-1"}\n\n' });
  });
  return { counts: () => ({ starts, seeds }), failNext: () => { fail = true; } };
}

for (const mobile of [false, true]) {
  test(`explicit chat start and history reuse (${mobile ? 'mobile' : 'desktop'})`, async ({ page }) => {
    if (mobile) await page.setViewportSize({ width: 390, height: 844 });
    const api = await setup(page);
    await page.goto(path);
    if (mobile) await page.getByRole('button', { name: 'Chat', exact: true }).click();
    await expect(page.getByRole('button', { name: 'Start chat', exact: true })).toBeVisible();
    await expect(page.getByPlaceholder('Ask about the story...')).toHaveCount(0);
    expect(api.counts()).toEqual({ starts: 0, seeds: 0 });
    await page.getByRole('button', { name: 'Start chat', exact: true }).click();
    await expect(page.getByRole('status')).toContainText('Starting your conversation');
    await expect(page.getByText(opening.content)).toBeVisible();
    await expect(page.getByPlaceholder('Ask about the story...')).toBeEnabled();
    expect(api.counts()).toEqual({ starts: 1, seeds: 1 });
    if (!mobile) {
      await page.getByPlaceholder('Ask about the story...').fill('Tell me more about the river.');
      await page.getByRole('button', { name: 'Send message' }).click();
      await expect(page.getByText('Tell me more about the river.', { exact: true })).toBeVisible();
      await expect(page.getByText('Let’s explore that memory.', { exact: true })).toBeVisible();
      await expect(page.getByPlaceholder('Ask about the story...')).toBeEnabled();
      await page.getByRole('button', { name: 'Versions', exact: true }).click();
      await page.getByRole('button', { name: 'AI Persona', exact: true }).click();
      await expect(page.getByPlaceholder('Ask about the story...')).toBeEnabled();
      expect(api.counts().seeds).toBe(1);
    }
    await page.reload();
    if (mobile) await page.getByRole('button', { name: 'Chat', exact: true }).click();
    await expect(page.getByRole('button', { name: 'Start chat', exact: true })).toBeVisible();
    await expect(page.getByText(opening.content)).toHaveCount(0);
    await page.getByRole('button', { name: 'Start chat', exact: true }).click();
    await expect(page.getByText(opening.content)).toBeVisible();
    expect(api.counts()).toEqual({ starts: 1, seeds: 1 });
  });
}

test('chat start failure offers retry without creating another session', async ({ page }) => {
  const api = await setup(page); api.failNext();
  await page.goto(path);
  await page.getByRole('button', { name: 'Start chat', exact: true }).click();
  await expect(page.getByRole('alert')).toContainText('Try again shortly');
  await expect(page.getByPlaceholder('Ask about the story...')).toHaveCount(0);
  await page.getByRole('button', { name: 'Retry start chat' }).click();
  await expect(page.getByPlaceholder('Ask about the story...')).toBeEnabled();
  expect(api.counts()).toEqual({ starts: 1, seeds: 2 });
});

test('Discuss summary waits for explicit start and does not repeat on tool remount', async ({ page }) => {
  const api = await setup(page, true, true);
  await page.goto(`${path}?conversation_id=conv-1`);
  await expect(page.getByRole('button', { name: 'Start chat', exact: true })).toBeVisible();
  expect(api.counts().seeds).toBe(0);
  await page.getByRole('button', { name: 'Start chat', exact: true }).click();
  await expect(page.getByPlaceholder('Ask about the story...')).toBeEnabled();
  await page.getByRole('button', { name: 'Versions', exact: true }).click();
  await page.getByRole('button', { name: 'AI Persona', exact: true }).click();
  await expect(page.getByPlaceholder('Ask about the story...')).toBeEnabled();
  expect(api.counts()).toEqual({ starts: 0, seeds: 1 });
});

for (const action of ['save', 'context', 'rewrite']) {
  test(`${action} before chat does not generate an opening`, async ({ page }) => {
    const api = await setup(page);
    await page.route('**/api/stories/story-1/evolution/save-draft', (route) => route.fulfill({ json: { id: 'draft-1', content: 'Updated memory' } }));
    await page.route('**/api/stories/story-1/context/extract', (route) => route.fulfill({ json: { status: 'extracting' } }));
    await page.route('**/api/stories/story-1/rewrite', (route) => route.fulfill({ contentType: 'text/event-stream', body: 'data: {"type":"done","version_id":"draft-1","version_number":2}\n\n' }));
    await page.goto(path);
    await expect(page.getByRole('button', { name: 'Start chat', exact: true })).toBeVisible();
    const request = page.waitForRequest((req) => req.method() === 'POST' && req.url().endsWith('/evolution'));
    if (action === 'save') {
      await page.locator('[contenteditable="true"]').fill('Updated memory');
      await page.getByRole('button', { name: 'Save draft', exact: true }).click();
    } else if (action === 'context') {
      await page.getByRole('button', { name: 'Context', exact: true }).click();
    } else {
      await page.getByRole('button', { name: 'Rewrite', exact: true }).click();
      await page.getByRole('button', { name: 'Rewrite Story', exact: true }).click();
    }
    await request;
    await page.getByRole('button', { name: 'AI Persona', exact: true }).click();
    await expect(page.getByRole('button', { name: 'Start chat', exact: true })).toBeVisible();
    expect(api.counts()).toEqual({ starts: 1, seeds: 0 });
  });
}

test('discard and reopen requires another explicit start', async ({ page }) => {
  const api = await setup(page);
  await page.route('**/api/stories/story-1/evolution/discard-active', (route) => route.fulfill({ json: { story_deleted: false } }));
  await page.goto(path);
  await page.getByRole('button', { name: 'Start chat', exact: true }).click();
  await expect(page.getByPlaceholder('Ask about the story...')).toBeEnabled();
  await page.getByRole('button', { name: 'Discard session', exact: true }).click();
  await page.getByRole('alertdialog').getByRole('button', { name: 'Discard session', exact: true }).click();
  await expect(page).not.toHaveURL(/\/evolve/);
  await page.goto(path);
  await expect(page.getByRole('button', { name: 'Start chat', exact: true })).toBeVisible();
  await expect(page.getByPlaceholder('Ask about the story...')).toHaveCount(0);
  expect(api.counts().seeds).toBe(1);
});
