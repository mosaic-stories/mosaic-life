import { it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, act } from '@testing-library/react';
import { useEvolveWorkspaceStore } from '../store/useEvolveWorkspaceStore';
const mocks = vi.hoisted(() => ({ send: vi.fn(), start: vi.fn(), status: 'complete' as 'complete' | 'streaming' | 'error' }));
vi.mock('@/features/ai-chat/hooks/useAIChat', () => ({
  useAIChat: () => ({ messages: [{ role: 'assistant', content: 'Existing opening', status: mocks.status }],
    isStreaming: false, error: null, sendMessage: mocks.send,
    retryLastMessage: vi.fn(), clearError: vi.fn() }),
}));
vi.mock('../hooks/useConversationSeed', () => ({ useConversationSeed: () => mocks.start }));
vi.mock('../components/PersonaSelector', () => ({
  PersonaSelector: ({ disabled }: { disabled: boolean }) => <button disabled={disabled}>Persona</button>,
}));
vi.mock('streamdown', () => ({ Streamdown: ({ children, isAnimating }: { children: React.ReactNode; isAnimating: boolean }) => <div data-streaming={isAnimating}>{children}</div> }));
vi.mock('streamdown/styles.css', () => ({}));
import { AIChatTool } from './AIChatTool';
beforeEach(() => {
  vi.resetAllMocks();
  mocks.status = 'complete';
  useEvolveWorkspaceStore.getState().reset();
  Element.prototype.scrollIntoView = vi.fn();
});
const view = () => render(<AIChatTool legacyId="legacy-1" storyId="story-1" conversationId="conv-1" />);
const activate = (status: 'starting' | 'ready' | 'error', error?: string) => {
  act(() => useEvolveWorkspaceStore.getState().setChatActivation('biographer', {
    status, error, controller: new AbortController(),
  }));
};
it('hides existing history and composer until Start chat is selected', () => {
  view();
  expect(screen.queryByText('Existing opening')).toBeNull();
  expect(screen.queryByRole('textbox')).toBeNull();
  expect(mocks.start).not.toHaveBeenCalled();
  fireEvent.click(screen.getByRole('button', { name: 'Start chat' }));
  expect(mocks.start).toHaveBeenCalledTimes(1);
});
it('shows starting feedback and locks persona selection', () => {
  view(); activate('starting');
  expect(screen.getByRole('status').textContent).toContain('Starting your conversation');
  expect((screen.getByRole('button', { name: 'Persona' }) as HTMLButtonElement).disabled).toBe(true);
  expect(screen.queryByRole('textbox')).toBeNull();
  expect(screen.queryByRole('button', { name: 'Start chat' })).toBeNull();
});
it('reveals the opening and accepts the first prompt after initialization', () => {
  view(); activate('ready');
  expect(screen.getByText('Existing opening')).toBeTruthy();
  const textarea = screen.getByRole('textbox');
  fireEvent.change(textarea, { target: { value: 'Tell me more' } });
  fireEvent.keyDown(textarea, { key: 'Enter' });
  expect(mocks.send).toHaveBeenCalledWith('Tell me more');
});
it('preserves readiness across remounts, gates another persona, and resets on exit', () => {
  const first = view(); activate('ready'); first.unmount(); view();
  expect(screen.getByRole('textbox')).toBeTruthy();
  act(() => useEvolveWorkspaceStore.getState().setActivePersona('friend'));
  expect(screen.queryByRole('textbox')).toBeNull();
  act(() => useEvolveWorkspaceStore.getState().setActivePersona('biographer'));
  expect(screen.getByRole('textbox')).toBeTruthy();
  act(() => useEvolveWorkspaceStore.getState().reset());
  expect(screen.queryByRole('textbox')).toBeNull();
});
it('offers retry and keeps the composer hidden after failure', () => {
  view(); activate('error', 'Opening unavailable');
  expect(screen.getByRole('alert').textContent).toBe('Opening unavailable');
  expect(screen.queryByRole('textbox')).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Retry start chat' }));
  expect(mocks.start).toHaveBeenCalledTimes(1);
});


it('shows incoming text through the streaming renderer before sending becomes available', () => {
  mocks.status = 'streaming';
  view(); activate('starting');
  expect(screen.getByText('Existing opening').getAttribute('data-streaming')).toBe('true');
  expect(screen.queryByRole('textbox')).toBeNull();
  expect(screen.queryByRole('button', { name: 'Send message' })).toBeNull();
});

it('retains partial text visibly marked as interrupted alongside retry', () => {
  mocks.status = 'error';
  view(); activate('error', 'Disconnected');
  expect(screen.getByText('Existing opening')).toBeTruthy();
  expect(screen.getByText('Response interrupted.')).toBeTruthy();
  expect(screen.getByRole('button', { name: 'Retry start chat' })).toBeTruthy();
  expect(screen.queryByRole('textbox')).toBeNull();
});
