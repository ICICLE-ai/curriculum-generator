import { useCallback, useEffect, useRef, useState } from 'react';
import { getLlmCompletionsUrl } from '../services/llm';
import { runAgentTurn } from '../utils/assistant/agent';
import { DEFAULT_DRAFT } from '../utils/assistant/draft';
import { SCREEN_HELPER_PROMPT, screenActions, screenContext } from '../utils/assistant/screen';
import { readChatStream } from '../utils/assistant/stream';
import { executeTool, TOOL_DEFINITIONS } from '../utils/assistant/tools';
import type { ChatMessage } from '../utils/assistant/types';
import { cleanTapisUsername } from '../utils/format';
import { parseJwt } from '../utils/jwt';
import { getStoredToken } from '../utils/storage';

const STORAGE_KEY = 'scd_screen_assistant_v1'; // separate from the Assistant page's conversation

// Look-ups only. Everything that proposes, submits, shows cards or changes the course draft stays on the Assistant page.
const READ_ONLY_TOOLS = new Set([
  'list_jobs', 'get_job_status', 'get_job_failures', 'get_rerun_status', 'list_datasets', 'inspect_dataset',
  'search_datasets', 'get_evaluation_findings', 'get_revision_results',
]);

let seq = 0;
const newMsg = (m: Omit<ChatMessage, 'id' | 'at'>): ChatMessage => ({ ...m, id: `s${Date.now()}-${seq++}`, at: Date.now() });

function load(): ChatMessage[] {
  try {
    const m = JSON.parse(localStorage.getItem(STORAGE_KEY) || 'null');
    if (Array.isArray(m)) return m;
  } catch {
    // bad or blocked storage: start fresh
  }
  return [];
}

/** The drawer's assistant: same chat shape as useCurriculumAgent, but only questions and on-screen edits. */
export function useScreenAssistant() {
  const [messages, setMessages] = useState<ChatMessage[]>(load);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const ref = useRef(messages);
  const turnRef = useRef(false);
  const pendingRef = useRef(false);

  const post = useCallback((m: Omit<ChatMessage, 'id' | 'at'>) => {
    ref.current = [...ref.current, newMsg(m)];
    setMessages(ref.current);
  }, []);

  useEffect(() => {
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(messages));
    } catch {
      // storage full or blocked: keep working in memory
    }
  }, [messages]);

  const runOnce = useCallback(async () => {
    setError(null);
    setStatus('Thinking...');
    try {
      const token = getStoredToken();
      const decoded = token ? parseJwt(token) : null;
      if (!token || !decoded || decoded.isExpired) throw new Error('Your session has expired. Please sign in again.');
      const username = cleanTapisUsername(decoded.payload['tapis/username'] || (decoded.payload.sub as string) || '');
      const actions = screenActions(); // the page the educator is on right now
      const readOnly = TOOL_DEFINITIONS.filter((d) => READ_ONLY_TOOLS.has((d as { function: { name: string } }).function.name));
      // A read-only tool never touches these; they exist only to satisfy ToolContext
      const ctx = { token, username, getDraft: () => DEFAULT_DRAFT, setDraft: () => {}, postCard: () => {}, hfInfos: new Map(), setDatasetPlan: () => {} };
      const { text } = await runAgentTurn(ref.current, {
        llm: async (body) => {
          const resp = await fetch(getLlmCompletionsUrl(), {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
            body: JSON.stringify({ ...body, stream: true }),
          });
          if (!resp.ok || !resp.body) throw new Error(`The AI service failed (${resp.status}). Please try again.`);
          return readChatStream(resp.body, (name) => setStatus(READ_ONLY_TOOLS.has(name) ? 'Looking that up...' : 'Updating the page...'));
        },
        tools: {
          definitions: [...readOnly, ...(actions?.definitions ?? [])],
          run: async (name, args) => {
            // The allow-list is enforced here, not just by which tools were offered
            if (READ_ONLY_TOOLS.has(name)) return executeTool(name, args, ctx);
            const pageTool = actions?.definitions.some((d) => (d as { function: { name: string } }).function.name === name);
            return pageTool ? actions!.run(name, args ?? {}) : { error: `${name} is not available here. Point the teacher to the page's buttons or the Assistant page.` };
          },
        },
        context: screenContext,
        system: { prompt: SCREEN_HELPER_PROMPT, contextHeading: "Educator's screen" },
      });
      if (text) post({ role: 'assistant', text });
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }, [post]);

  // One turn at a time; a message sent meanwhile is answered by one more turn
  const runTurn = useCallback(async () => {
    if (turnRef.current) {
      pendingRef.current = true;
      return;
    }
    turnRef.current = true;
    setBusy(true);
    try {
      do {
        pendingRef.current = false;
        await runOnce();
      } while (pendingRef.current);
    } finally {
      turnRef.current = false;
      setBusy(false);
      setStatus(null);
    }
  }, [runOnce]);

  const send = useCallback(
    async (text: string) => {
      if (!text.trim()) return;
      post({ role: 'user', text: text.trim() });
      await runTurn();
    },
    [post, runTurn]
  );

  const reset = useCallback(() => {
    ref.current = [];
    setMessages([]);
    setError(null);
  }, []);

  return { state: { messages }, busy, status, error, send, reset };
}

export type ScreenAssistant = ReturnType<typeof useScreenAssistant>;
