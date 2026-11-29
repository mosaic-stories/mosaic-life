import { useState, useRef, useEffect } from 'react';
import { Send, RotateCcw } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Textarea } from '@/components/ui/textarea';
import { useAIChat } from '@/features/ai-chat/hooks/useAIChat';
import { useConversationSeed } from '../hooks/useConversationSeed';
import { PersonaSelector } from '../components/PersonaSelector';
import { useEvolveWorkspaceStore } from '../store/useEvolveWorkspaceStore';
import { Streamdown } from 'streamdown';
import 'streamdown/styles.css';

interface AIChatToolProps {
  legacyId: string;
  storyId: string;
  conversationId: string | null;
}

export function AIChatTool({ legacyId, storyId, conversationId }: AIChatToolProps) {
  const [input, setInput] = useState('');
  const messagesEndRef = useRef<HTMLDivElement>(null);
  const activePersonaId = useEvolveWorkspaceStore((s) => s.activePersonaId);
  const activation = useEvolveWorkspaceStore((s) => s.chatActivation[activePersonaId]);
  const startChat = useConversationSeed(conversationId, storyId, legacyId);
  const isStarting = activation?.status === 'starting';
  const isReady = activation?.status === 'ready';

  const {
    messages,
    isStreaming,
    error,
    sendMessage,
    retryLastMessage,
    clearError,
  } = useAIChat({
    legacyId,
    personaId: activePersonaId,
    conversationId,
    autoCreate: false,
    managedHistory: true,
    streamSignal: activation?.controller.signal,
  });

  const showTranscript = !!activation && messages.some((message) => message.content.trim());

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, isReady]);

  const handleSend = async () => {
    const trimmed = input.trim();
    if (!trimmed || !isReady || isStreaming) return;
    setInput('');
    await sendMessage(trimmed);
  };

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
  };

  return (
    <div className="flex flex-col h-full">
      {/* Persona selector */}
      <PersonaSelector disabled={isStreaming || isStarting} />

      {!isReady && (
        <div className={showTranscript
          ? 'shrink-0 flex flex-col items-center gap-3 p-3 text-center'
          : 'flex-1 flex flex-col items-center justify-center gap-3 p-6 text-center'}>
          {isStarting ? (
            <p role="status" className="text-sm text-neutral-500">Starting your conversation…</p>
          ) : (
            <>
              <p className="text-sm text-neutral-500">Start a chat when you’re ready to explore this story.</p>
              {activation?.error && <p role="alert" className="text-sm text-red-700">{activation.error}</p>}
              <Button onClick={() => void startChat()}>{activation?.error ? 'Retry start chat' : 'Start chat'}</Button>
            </>
          )}
        </div>
      )}

      {showTranscript && (
        <>
          {/* Messages */}
          <div className="flex-1 overflow-y-auto px-3 py-3 space-y-3">
            {messages.map((msg, i) => (
              <div
                key={i}
                className={`text-sm rounded-lg px-3 py-2 ${
                  msg.role === 'user'
                    ? 'bg-theme-primary/10 ml-4'
                    : msg.role === 'assistant'
                      ? 'bg-neutral-50 mr-4'
                      : 'bg-red-50 text-red-700'
                }`}
              >
                {msg.role === 'assistant' ? (
                  <Streamdown isAnimating={msg.status === 'streaming'} caret="block">
                    {msg.content}
                  </Streamdown>
                ) : (
                  <span className="whitespace-pre-wrap">{msg.content}</span>
                )}
                {msg.status === 'error' && (
                  <p className="mt-1 text-xs text-red-700">Response interrupted.</p>
                )}
              </div>
            ))}
            <div ref={messagesEndRef} />
          </div>

        </>
      )}

      {isReady && (
        <>
          {/* Error */}
          {error && (
            <div className="px-3 py-2 bg-red-50 text-red-700 text-xs flex items-center justify-between">
              <span>{error}</span>
              <div className="flex gap-1">
                <Button size="sm" variant="ghost" aria-label="Retry message" onClick={retryLastMessage}>
                  <RotateCcw className="h-3 w-3" />
                </Button>
                <Button size="sm" variant="ghost" onClick={clearError}>
                  Dismiss
                </Button>
              </div>
            </div>
          )}

          {/* Input */}
          <div className="p-3 border-t shrink-0">
            <div className="flex gap-2">
              <Textarea
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={handleKeyDown}
                placeholder="Ask about the story..."
                className="min-h-[60px] max-h-[120px] text-sm resize-none"
                disabled={isStreaming}
              />
              <Button
                size="sm"
                aria-label="Send message"
                onClick={handleSend}
                disabled={!input.trim() || isStreaming}
                className="self-end"
              >
                <Send className="h-4 w-4" />
              </Button>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
