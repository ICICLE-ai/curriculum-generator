import React, { useEffect, useRef, useState } from 'react';
import { Send } from 'lucide-react';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import remarkMath from 'remark-math';
import rehypeKatex from 'rehype-katex';
import 'katex/dist/katex.min.css';
import { AssistantCard } from './AssistantCard';
import type { ChatMessage, CurriculumAgent } from '../../utils/assistant/types';

// Editors that need the whole chat width instead of shrinking to their content
const WIDE_CARDS = new Set(['week_plan', 'review', 'upload', 'hf_datasets', 'dataset_plan']);

// remark-math only knows $...$ / $$...$$ (display only when $$ sits on its own lines); models often write \(...\) and \[...\]
const toDollarMath = (s: string) => s.replace(/\\\[([\s\S]+?)\\\]/g, '\n$$$$\n$1\n$$$$\n').replace(/\\\(([\s\S]+?)\\\)/g, '$$$1$$');

const MessageText: React.FC<{ text: string }> = ({ text }) => (
  <div className="assistant-text">
    <Markdown
      remarkPlugins={[remarkGfm, remarkMath]}
      rehypePlugins={[rehypeKatex]}
      components={{ a: ({ node: _node, ...props }) => <a {...props} target="_blank" rel="noopener noreferrer" /> }}
    >
      {toDollarMath(text)}
    </Markdown>
  </div>
);

/** What the chat needs from either assistant (the Assistant page's agent or the drawer's screen helper) */
export interface ChatAgent {
  state: { messages: ChatMessage[] };
  busy: boolean;
  status: string | null;
  error: string | null;
  send(text: string): Promise<void>;
}

interface ChatViewProps {
  agent: ChatAgent;
  /** The full agent, to render cards; the drawer's helper never posts any */
  cardAgent?: CurriculumAgent;
  onOpenFiles?: (jobUuid: string) => void;
  /** Distinct per mounted view, since the page and the drawer can both exist */
  inputId: string;
  placeholder?: string;
  emptyText?: string;
}

// The conversation and composer, shared by the Assistant page and the drawer on every other page
export const ChatView: React.FC<ChatViewProps> = ({ agent, cardAgent, onOpenFiles, inputId, placeholder, emptyText }) => {
  const { messages } = agent.state;
  const [text, setText] = useState('');
  const endRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    endRef.current?.scrollIntoView?.({ block: 'end' });
  }, [messages.length, agent.busy]);

  const send = () => {
    const t = text.trim();
    if (!t) return; // sending during a turn is fine: it is answered in the next turn
    setText('');
    agent.send(t);
  };

  return (
    <div className="assistant-chat">
      <div className="assistant-log" data-tour={`${inputId}-log`} role="log" aria-live="polite" aria-label="Conversation">
        {messages.length === 0 && <p className="muted">{emptyText ?? 'Say hello, or describe the course you want to build, for example "a 6-week plant disease unit for 10th graders".'}</p>}
        {messages.map((m) =>
          m.role === 'event' ? (
            <div key={m.id} className="assistant-event">{m.text}</div>
          ) : (
            <div key={m.id} className={`assistant-msg assistant-msg-${m.role}${m.card && WIDE_CARDS.has(m.card.kind) ? ' assistant-msg-wide' : ''}`}>
              {m.text && <MessageText text={m.text} />}
              {m.card && cardAgent && <div className="assistant-card"><AssistantCard card={m.card} agent={cardAgent} onOpenFiles={onOpenFiles} /></div>}
            </div>
          )
        )}
        {agent.busy && <div className="assistant-msg assistant-msg-assistant muted" role="status">{agent.status ?? 'Thinking...'}</div>}
        {agent.error && <div role="alert" className="alert alert-error">{agent.error}</div>}
        <div ref={endRef} />
      </div>

      <form className="assistant-composer" onSubmit={(e) => { e.preventDefault(); send(); }}>
        <label htmlFor={inputId} className="sr-only">Your message</label>
        <textarea
          id={inputId}
          data-tour={inputId}
          rows={2}
          value={text}
          placeholder={placeholder ?? 'Type your message. Enter to send, Shift+Enter for a new line.'}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(); }
          }}
        />
        <button type="submit" className="btn btn-primary" disabled={!text.trim()}>
          <Send size={14} aria-hidden="true" /><span>Send</span>
        </button>
      </form>
    </div>
  );
};
