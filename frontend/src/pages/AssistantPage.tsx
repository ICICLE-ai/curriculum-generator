import React, { useState } from 'react';
import { RotateCcw } from 'lucide-react';
import { PageHeader } from '../components/ui';
import { BackgroundTasksPanel } from '../components/assistant/BackgroundTasksPanel';
import { ChatView } from '../components/assistant/ChatView';
import { useScreenReport } from '../utils/assistant/screen';
import type { CurriculumAgent } from '../utils/assistant/types';

// The agent is owned by App so a turn or a running job survives switching tabs
export const AssistantPage: React.FC<{ agent: CurriculumAgent; onOpenFiles?: (jobUuid: string) => void }> = ({ agent, onOpenFiles }) => {
  const [confirmReset, setConfirmReset] = useState(false);
  useScreenReport('Assistant'); // the conversation itself is the screen

  return (
    <div className="page-container assistant-page">
      <PageHeader
        title="Curriculum Assistant"
        description="Tell me about your course and I will set everything up with you."
        actions={
          confirmReset ? (
            <div className="row-wrap" role="alert">
              <span>Erase this conversation?</span>
              <button type="button" className="btn btn-sm btn-primary" onClick={() => { agent.reset(); setConfirmReset(false); }}>Yes, start over</button>
              <button type="button" className="btn btn-sm btn-secondary" onClick={() => setConfirmReset(false)}>Keep it</button>
            </div>
          ) : (
            <button type="button" className="btn btn-secondary" data-tour="start-over" onClick={() => setConfirmReset(true)}>
              <RotateCcw size={14} aria-hidden="true" /><span>Start over</span>
            </button>
          )
        }
      />

      <div className="assistant-body">
        <BackgroundTasksPanel agent={agent} />
        <ChatView agent={agent} cardAgent={agent} onOpenFiles={onOpenFiles} inputId="assistant-input" />
      </div>
    </div>
  );
};
