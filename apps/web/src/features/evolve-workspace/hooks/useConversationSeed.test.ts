import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { useConversationSeed } from './useConversationSeed';
import { useEvolveWorkspaceStore } from '../store/useEvolveWorkspaceStore';
import { useAIChatStore } from '@/features/ai-chat/store/aiChatStore';
import type { Message } from '@/features/ai-chat/api/ai';

const mocks = vi.hoisted(() => ({ ensure: vi.fn(), history: vi.fn(), seed: vi.fn() }));
vi.mock('./useEnsureEvolveSession', () => ({ useEnsureEvolveSession: () => mocks.ensure }));
vi.mock('@/features/ai-chat/api/ai', () => ({ getMessages: mocks.history }));
vi.mock('../api/seed', () => ({ streamSeed: mocks.seed }));
const opening = { id: 'opening', role: 'assistant', content: 'Tell me about this memory.' } as Message;
const status = () => useEvolveWorkspaceStore.getState().chatActivation.biographer?.status;

beforeEach(() => {
  useEvolveWorkspaceStore.getState().reset();
  useAIChatStore.getState().reset();
  vi.resetAllMocks();
  mocks.ensure.mockResolvedValue({ conversationId: 'conv-1' });
  mocks.history.mockResolvedValue({ messages: [] });
  mocks.seed.mockReturnValue(new AbortController());
});

describe('explicit conversation initialization', () => {
  it('does nothing on mount, including when a conversation already exists', () => {
    renderHook(() => useConversationSeed('conv-1', 'story-1', 'legacy-1'));
    expect(mocks.history).not.toHaveBeenCalled();
    expect(mocks.seed).not.toHaveBeenCalled();
    expect(mocks.ensure).not.toHaveBeenCalled();
  });

  it('waits for authoritative history before deciding whether to seed', async () => {
    let load!: (value: { messages: Message[] }) => void;
    mocks.history.mockReturnValue(new Promise((resolve) => { load = resolve; }));
    const { result } = renderHook(() => useConversationSeed('conv-1', 'story-1', 'legacy-1'));
    let start!: Promise<void>;
    act(() => { start = result.current(); });
    expect(status()).toBe('starting');
    expect(mocks.seed).not.toHaveBeenCalled();
    await act(async () => { load({ messages: [opening] }); await start; });
    expect(status()).toBe('ready');
    expect(mocks.seed).not.toHaveBeenCalled();
    expect(useAIChatStore.getState().getActiveMessages()[0].content).toBe(opening.content);
  });

  it('starts once and survives remounts while the opening is pending', async () => {
    const hook = renderHook(() => useConversationSeed(null, 'story-1', 'legacy-1'));
    let start!: Promise<void>;
    await act(async () => { start = hook.result.current(); });
    expect(mocks.seed).toHaveBeenCalledTimes(1);
    hook.unmount();
    const remount = renderHook(() => useConversationSeed('conv-1', 'story-1', 'legacy-1'));
    await act(async () => { await remount.result.current(); });
    expect(mocks.seed).toHaveBeenCalledTimes(1);
    mocks.history.mockResolvedValue({ messages: [opening] });
    await act(async () => { mocks.seed.mock.calls[0][3]('opening'); await start; });
    expect(status()).toBe('ready');
    expect(mocks.ensure).toHaveBeenCalledTimes(1);
  });

  it('retries a lost done event by reloading the persisted opening', async () => {
    const { result } = renderHook(() => useConversationSeed('conv-1', 'story-1', 'legacy-1'));
    let start!: Promise<void>;
    await act(async () => { start = result.current(); });
    await act(async () => { mocks.seed.mock.calls[0][4]('Disconnected'); await start; });
    expect(status()).toBe('error');
    mocks.history.mockResolvedValue({ messages: [opening] });
    await act(async () => { await result.current(); });
    expect(status()).toBe('ready');
    expect(mocks.seed).toHaveBeenCalledTimes(1);
  });

  it('waits for Start chat before appending a summary and recovers a persisted summary on retry', async () => {
    useEvolveWorkspaceStore.getState().setSeedMode('evolve_summary');
    mocks.history.mockResolvedValue({ messages: [opening] });
    const { result } = renderHook(() => useConversationSeed('conv-1', 'story-1', 'legacy-1'));
    expect(mocks.seed).not.toHaveBeenCalled();
    let start!: Promise<void>;
    await act(async () => { start = result.current(); });
    expect(mocks.seed.mock.calls[0][5]).toBe('evolve_summary');
    await act(async () => { mocks.seed.mock.calls[0][4]('Lost connection'); await start; });
    mocks.history.mockResolvedValue({ messages: [opening, { ...opening, id: 'summary' }] });
    await act(async () => { await result.current(); });
    expect(mocks.seed).toHaveBeenCalledTimes(1);
    expect(status()).toBe('ready');
    expect(useEvolveWorkspaceStore.getState().seedMode).toBe('default');
  });

  it('cancels on workspace reset and ignores late history results', async () => {
    let load!: (value: { messages: Message[] }) => void;
    mocks.history.mockReturnValue(new Promise((resolve) => { load = resolve; }));
    const { result } = renderHook(() => useConversationSeed('conv-1', 'story-1', 'legacy-1'));
    let start!: Promise<void>;
    act(() => { start = result.current(); });
    act(() => { useEvolveWorkspaceStore.getState().reset(); useAIChatStore.getState().reset(); });
    await act(async () => { load({ messages: [opening] }); await start; });
    expect(status()).toBeUndefined();
    expect(useAIChatStore.getState().getActiveMessages()).toEqual([]);
    expect(mocks.seed).not.toHaveBeenCalled();
  });

  it('aborts the seed when discarded', async () => {
    const stream = new AbortController();
    mocks.seed.mockReturnValue(stream);
    const { result } = renderHook(() => useConversationSeed('conv-1', 'story-1', 'legacy-1'));
    let start!: Promise<void>;
    await act(async () => { start = result.current(); });
    await act(async () => { useEvolveWorkspaceStore.getState().reset(); await start; });
    expect(stream.signal.aborted).toBe(true);
    useAIChatStore.getState().reset();
    act(() => mocks.seed.mock.calls[0][2]('Late discarded text'));
    expect(useAIChatStore.getState().getActiveMessages()).toEqual([]);
    expect(status()).toBeUndefined();
  });

  it('reports history failures and empty openings as retryable errors', async () => {
    mocks.history.mockRejectedValueOnce(new Error('History unavailable'));
    const { result } = renderHook(() => useConversationSeed('conv-1', 'story-1', 'legacy-1'));
    await act(async () => { await result.current(); });
    expect(status()).toBe('error');
    let start!: Promise<void>;
    await act(async () => { start = result.current(); });
    await act(async () => { mocks.seed.mock.calls[0][3](''); await start; });
    expect(status()).toBe('error');
    expect(useEvolveWorkspaceStore.getState().chatActivation.biographer.error).toContain('empty');
  });
});

it.each(['default', 'evolve_summary'] as const)('renders %s chunks before done and reconciles one saved response', async (mode) => {
  useEvolveWorkspaceStore.getState().setSeedMode(mode);
  const history = mode === 'evolve_summary' ? [opening] : [];
  mocks.history.mockResolvedValue({ messages: history });
  const hook = renderHook(() => useConversationSeed('conv-1', 'story-1', 'legacy-1'));
  let start!: Promise<void>;
  await act(async () => { start = hook.result.current(); });
  act(() => mocks.seed.mock.calls[0][2]('First words'));
  expect(useAIChatStore.getState().getActiveMessages().at(-1)).toMatchObject({ content: 'First words', status: 'streaming' });
  expect(status()).toBe('starting');
  hook.unmount();
  const remount = renderHook(() => useConversationSeed('conv-1', 'story-1', 'legacy-1'));
  await act(async () => { await remount.result.current(); });
  act(() => mocks.seed.mock.calls[0][2](' and more.'));
  expect(useAIChatStore.getState().getActiveMessages().at(-1)?.content).toBe('First words and more.');
  expect(mocks.seed).toHaveBeenCalledTimes(1);
  let load!: (value: { messages: Message[] }) => void;
  mocks.history.mockReturnValue(new Promise((resolve) => { load = resolve; }));
  await act(async () => { mocks.seed.mock.calls[0][3]('saved-opening'); });
  expect(status()).toBe('starting');
  expect(useAIChatStore.getState().getActiveMessages().at(-1)?.content).toBe('First words and more.');
  const saved = { ...opening, id: 'saved-opening', content: 'First words and more.' };
  await act(async () => { load({ messages: [...history, saved] }); await start; });
  expect(status()).toBe('ready');
  expect(useAIChatStore.getState().getActiveMessages().map((message) => message.id)).toEqual([...history.map((message) => message.id), 'saved-opening']);
});

it('retains a failed partial response and replaces it with fresh history on retry', async () => {
  const { result } = renderHook(() => useConversationSeed('conv-1', 'story-1', 'legacy-1'));
  let start!: Promise<void>;
  await act(async () => { start = result.current(); });
  act(() => mocks.seed.mock.calls[0][2]('Interrupted words'));
  await act(async () => { mocks.seed.mock.calls[0][4]('Disconnected'); await start; });
  expect(useAIChatStore.getState().getActiveMessages().at(-1)).toMatchObject({ content: 'Interrupted words', status: 'error' });
  act(() => mocks.seed.mock.calls[0][2](' stale chunk'));
  expect(useAIChatStore.getState().getActiveMessages().at(-1)?.content).toBe('Interrupted words');
  await act(async () => { start = result.current(); });
  expect(useAIChatStore.getState().getActiveMessages()).toHaveLength(1);
  expect(useAIChatStore.getState().getActiveMessages()[0].content).toBe('');
  mocks.history.mockResolvedValue({ messages: [opening] });
  await act(async () => { mocks.seed.mock.calls[1][3]('opening'); await start; });
  expect(status()).toBe('ready');
  expect(useAIChatStore.getState().getActiveMessages()).toHaveLength(1);
});

it('loads the persisted opening after a 204 without leaving a placeholder', async () => {
  const { result } = renderHook(() => useConversationSeed('conv-1', 'story-1', 'legacy-1'));
  let start!: Promise<void>;
  await act(async () => { start = result.current(); });
  mocks.history.mockResolvedValue({ messages: [opening] });
  await act(async () => { mocks.seed.mock.calls[0][3](''); await start; });
  expect(status()).toBe('ready');
  expect(useAIChatStore.getState().getActiveMessages().map((message) => message.id)).toEqual(['opening']);
});
