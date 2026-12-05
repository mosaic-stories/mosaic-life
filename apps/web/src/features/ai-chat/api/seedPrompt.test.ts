import { describe, expect, it } from 'vitest';
import { http, HttpResponse } from 'msw';
import { server } from '@/test/mocks/server';
import { streamPromptSeed } from './seedPrompt';

function seedUrls() {
  const seen: string[] = [];
  server.use(
    http.post('*/api/ai/conversations/:id/seed', ({ request }) => {
      seen.push(new URL(request.url).search);
      return new HttpResponse(null, { status: 204 });
    }),
  );
  return seen;
}

function run(mode?: 'question') {
  return new Promise<void>((resolve) => {
    streamPromptSeed('conv-1', () => {}, () => {}, () => {}, resolve, mode);
  });
}

describe('streamPromptSeed', () => {
  it('asks for the question seed mode', async () => {
    const seen = seedUrls();
    await run('question');
    expect(seen).toEqual(['?seed_mode=question']);
  });

  it('asks for the question seed mode when no mode is given', async () => {
    const seen = seedUrls();
    await run();
    expect(seen).toEqual(['?seed_mode=question']);
  });
});
