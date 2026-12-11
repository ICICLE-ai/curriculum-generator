import React, { useEffect, useRef, useState } from 'react';
import { Maximize2, MessageCircle, X } from 'lucide-react';
import { ChatView } from './ChatView';
import type { ScreenAssistant } from '../../hooks/useScreenAssistant';

interface AssistantDrawerProps {
  helper: ScreenAssistant;
  pageLabel: string; // what the educator is looking at, shown so they know what "this" refers to
  onOpenFull: () => void;
}

// A help chat beside any page: answers questions about it and edits its fields, but launches nothing (that is the Assistant
// page's job). Its conversation is separate from the Assistant page's. Not modal: the page stays usable while it is open.
export const AssistantDrawer: React.FC<AssistantDrawerProps> = ({ helper, pageLabel, onOpenFull }) => {
  const [open, setOpen] = useState(false);
  const launcherRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    document.getElementById('drawer-input')?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setOpen(false);
        launcherRef.current?.focus();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open]);

  if (!open) {
    return (
      <button ref={launcherRef} type="button" className="assistant-launcher" data-tour="page-helper" onClick={() => setOpen(true)} aria-label="Ask about this page">
        <MessageCircle size={20} aria-hidden="true" />
        <span>Ask about this page</span>
        {helper.busy && <span className="assistant-launcher-dot" aria-hidden="true" />}
      </button>
    );
  }

  return (
    <aside className="assistant-drawer" aria-label="Assistant">
      <header className="assistant-drawer-head">
        <div>
          <strong>Page helper</strong>
          <div className="muted assistant-drawer-sub">Looking at: {pageLabel}</div>
        </div>
        <div className="row">
          <button type="button" className="btn btn-sm btn-secondary" onClick={onOpenFull} aria-label="Open the Assistant page, which can build and launch courses">
            <Maximize2 size={14} aria-hidden="true" />
          </button>
          <button type="button" className="btn btn-sm btn-secondary" onClick={() => setOpen(false)} aria-label="Close the page helper">
            <X size={14} aria-hidden="true" />
          </button>
        </div>
      </header>
      <div className="row-between">
        {helper.state.messages.length > 0 && <button type="button" className="btn btn-sm btn-secondary" onClick={helper.reset}>Clear</button>}
      </div>
      <ChatView
        agent={helper}
        inputId="drawer-input"
        placeholder={`Ask about ${pageLabel}, or anything else`}
        emptyText={`Ask what something on ${pageLabel} means, why a run failed, or to change a field here.`}
      />
    </aside>
  );
};
