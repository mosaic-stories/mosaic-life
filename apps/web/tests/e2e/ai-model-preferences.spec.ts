import { test, expect } from '@playwright/test';

test('AI preferences offer and save Claude 5.5 model aliases', async ({ page }) => {
  // Keep unrelated layout requests from expiring the mocked user session.
  await page.route((url) => url.pathname.startsWith('/api/'), (route) =>
    route.fulfill({ json: [] }),
  );
  await page.route('**/api/auth/providers', (route) => route.fulfill({
    json: { active: 'google', providers: ['google'] },
  }));
  await page.route('**/api/me', (route) => route.fulfill({
    json: { id: 'user-1', email: 'maya@example.com', name: 'Maya Lee' },
  }));
  const preferences = {
    theme: 'warm-amber',
    default_model: 'claude-sonnet-5-5',
    hidden_personas: [],
    activity_tracking_enabled: true,
  };
  await page.route('**/api/users/me/preferences', (route) => route.fulfill({
    json: preferences,
  }));

  await page.goto('/settings/ai');
  const model = page.getByRole('combobox');
  await expect(model).toContainText('Claude Sonnet 5.5');
  await model.click();
  await expect(page.getByRole('option', { name: /Claude Sonnet 5.5/ })).toBeVisible();
  await page.getByRole('option', { name: /Claude Haiku 5.5/ }).click();

  const request = page.waitForRequest((req) =>
    req.url().endsWith('/api/users/me/preferences') && req.method() === 'PATCH',
  );
  await page.getByRole('button', { name: 'Save Changes' }).click();
  expect((await request).postDataJSON()).toMatchObject({
    default_model: 'claude-haiku-5-5',
  });
});
