import { afterEach, expect, it, vi } from 'vitest';
import { streamSeed } from './seed';

afterEach(() => vi.unstubAllGlobals());
function run(response: Response) {
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue(response));
  const done = vi.fn();
  const error = vi.fn();
  streamSeed('conv-1', 'story-1', vi.fn(), done, error);
  return { done, error };
}
it('settles when another request has already seeded the conversation', async () => {
  const { done, error } = run(new Response(null, { status: 204 }));
  await vi.waitFor(() => expect(done).toHaveBeenCalledWith(''));
  expect(error).not.toHaveBeenCalled();
});
it('reports a stream ending without a done event instead of leaving Start chat pending', async () => {
  const { done, error } = run(new Response('data: {"type":"chunk","content":"Hello"}\n\n'));
  await vi.waitFor(() => expect(error).toHaveBeenCalledWith(expect.stringContaining('interrupted')));
  expect(done).not.toHaveBeenCalled();
});
it('accepts a completed opening', async () => {
  const { done, error } = run(new Response('data: {"type":"done","message_id":"msg-1"}\n\n'));
  await vi.waitFor(() => expect(done).toHaveBeenCalledWith('msg-1'));
  expect(error).not.toHaveBeenCalled();
});
it('reports an absent response body', async () => {
  const { error } = run(new Response(null));
  await vi.waitFor(() => expect(error).toHaveBeenCalledWith(expect.stringContaining('No opening')));
});
