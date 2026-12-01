import React, { useEffect, useMemo, useState } from 'react';
import { loadFindings } from '../../utils/assistant/revisionFiles';
import { buildRevisionPlan, rippleWarning, TARGET_WORDS, type Choice, type Finding, type RevisionTarget } from '../../utils/assistant/revision';
import type { CurriculumAgent } from '../../utils/assistant/types';
import { useSession } from './session';

const NOTE_TARGETS: Array<[RevisionTarget, string]> = [['slides', 'Slides'], ['starter', 'Practice code'], ['overview', 'Overview']];
const CHOICE_WORDS = { accepted: 'Accepted', edited: 'Edited', dismissed: 'Dismissed' };

// What the educator decides about the evaluation's findings; only Submit sends anything (as a new job, never touching this run)
export const FindingsCard: React.FC<{ agent: CurriculumAgent; jobUuid: string }> = ({ agent, jobUuid }) => {
  const { token } = useSession();
  const [findings, setFindings] = useState<Finding[] | null>(null);
  const [reviewUuid, setReviewUuid] = useState(jobUuid); // the eval job, which revisions start from
  const [allWeeks, setAllWeeks] = useState<number[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [choices, setChoices] = useState<Record<string, Choice | undefined>>({});
  const [editing, setEditing] = useState<string | null>(null);
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [noteTargets, setNoteTargets] = useState<Record<string, RevisionTarget[]>>({});
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!token) return;
    loadFindings(token, jobUuid).then(
      (r) => {
        if (r.error) return setLoadError(r.error);
        setReviewUuid(r.reviewUuid);
        setAllWeeks([...new Set(r.weekNumbers)].sort((a, b) => a - b));
        setFindings(r.findings);
      },
      (e) => setLoadError(e instanceof Error ? e.message : 'Could not read the lesson review.')
    );
  }, [token, jobUuid]);

  const weeks = useMemo(() => {
    const m = new Map<string, Finding[]>();
    for (const f of findings ?? []) m.set(f.module_id, [...(m.get(f.module_id) ?? []), f]);
    return [...m.entries()].sort((a, b) => a[1][0].week - b[1][0].week);
  }, [findings]);
  const plan = useMemo(() => buildRevisionPlan(findings ?? [], choices, notes, noteTargets), [findings, choices, notes, noteTargets]);

  const choose = (id: string, c: Choice | undefined) => setChoices((p) => ({ ...p, [id]: c }));
  const go = async () => {
    if (!plan) return;
    setSent(true);
    setError(null);
    try {
      await agent.revise(reviewUuid, plan);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not submit the revision.');
      setSent(false);
    }
  };

  if (loadError) return <p role="alert" className="text-danger mb-0">{loadError}</p>;
  if (!findings) return <p className="muted mb-0">Reading the lesson review...</p>;
  if (!findings.length) return <p className="muted mb-0">The review found nothing to change.</p>;

  return (
    <div className="stack-sm">
      <strong>How could the lessons be better?</strong>
      <p className="muted mb-0">Accept the changes you want, edit them, or dismiss them. Your original run stays as it is: a new copy is made.</p>
      {weeks.map(([id, list]) => {
        const week = list[0].week;
        const later = allWeeks.filter((w) => w > week); // every later week, findings or not
        const mine = plan?.weeks.find((w) => w.module_id === id);
        const ripple = mine && rippleWarning(week, later);
        const fromFindings = list.some((f) => f.target !== 'not_editable' && choices[f.id] && choices[f.id]!.state !== 'dismissed');
        return (
          <fieldset key={id} className="stack-sm">
            <legend><strong>Week {week}</strong></legend>
            <ul className="assistant-list">
              {list.map((f) => {
                const c = choices[f.id];
                return (
                  <li key={f.id} className={f.target === 'not_editable' ? 'muted' : undefined}>
                    <div>{f.plain_text}</div>
                    {f.target === 'not_editable' ? (
                      <em>This needs the week rebuilt from scratch, which this version can&apos;t do yet.</em>
                    ) : editing === f.id ? (
                      <div className="form-group">
                        <label htmlFor={`edit-${f.id}`} className="form-label">Your version of the change</label>
                        <textarea id={`edit-${f.id}`} rows={3} defaultValue={c?.state === 'edited' ? c.text : f.suggested_fix} onChange={(e) => choose(f.id, { state: 'edited', text: e.target.value })} />
                        <button type="button" className="btn btn-sm btn-secondary" onClick={() => setEditing(null)}>Done</button>
                      </div>
                    ) : (
                      <>
                        <div><strong>Suggested change ({TARGET_WORDS[f.target as RevisionTarget]}):</strong> {c?.state === 'edited' ? c.text : f.suggested_fix}</div>
                        <div className="row-wrap">
                          <button type="button" className="btn btn-sm btn-secondary" aria-pressed={c?.state === 'accepted'} onClick={() => choose(f.id, { state: 'accepted' })}>Accept</button>
                          <button type="button" className="btn btn-sm btn-secondary" aria-pressed={c?.state === 'edited'} onClick={() => { choose(f.id, { state: 'edited', text: c?.state === 'edited' ? c.text : f.suggested_fix }); setEditing(f.id); }}>Edit</button>
                          <button type="button" className="btn btn-sm btn-secondary" aria-pressed={c?.state === 'dismissed'} onClick={() => choose(f.id, { state: 'dismissed' })}>Dismiss</button>
                          {c && <span className="muted">{CHOICE_WORDS[c.state]}</span>}
                        </div>
                      </>
                    )}
                  </li>
                );
              })}
            </ul>
            <div className="form-group">
              <label htmlFor={`note-${id}`} className="form-label">Anything else for week {week}? (optional)</label>
              <textarea id={`note-${id}`} rows={2} value={notes[id] ?? ''} onChange={(e) => setNotes((p) => ({ ...p, [id]: e.target.value }))} />
            </div>
            {notes[id]?.trim() && !fromFindings && (
              <div role="group" aria-label={`What should change in week ${week}?`} className="row-wrap">
                <span>Change:</span>
                {NOTE_TARGETS.map(([t, label]) => (
                  <label key={t} className="checkbox-label">
                    <input
                      type="checkbox"
                      checked={noteTargets[id]?.includes(t) ?? false}
                      onChange={(e) => setNoteTargets((p) => ({ ...p, [id]: e.target.checked ? [...(p[id] ?? []), t] : (p[id] ?? []).filter((x) => x !== t) }))}
                    />{' '}
                    {label}
                  </label>
                ))}
              </div>
            )}
            {ripple && <div role="note" className="alert alert-warning">{ripple}</div>}
          </fieldset>
        );
      })}
      <div className="row-between">
        <span aria-live="polite">{plan ? plan.weeks.map((w) => `Week ${w.week}: ${w.targets.map((t) => TARGET_WORDS[t]).join(', ')}`).join('. ') : 'No changes chosen yet.'}</span>
        <button type="button" className="btn btn-primary" onClick={go} disabled={!plan || sent}>
          {sent ? 'Revision requested' : 'Submit changes'}
        </button>
      </div>
      {error && <div role="alert" className="alert alert-error">{error}</div>}
    </div>
  );
};
