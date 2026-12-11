// Educator-guided revision: mirrors digitalagedu/core/eval/revision_types.py; change both together.
export type RevisionTarget = 'slides' | 'starter' | 'overview';
export type FindingTarget = RevisionTarget | 'not_editable';

export const MAX_REQUESTS_PER_WEEK = 10;
export const MAX_REQUEST_CHARS = 1000;

export interface Finding {
  id: string;
  week: number;
  module_id: string;
  plain_text: string;
  suggested_fix: string;
  target: FindingTarget;
  source: string;
}
export interface FindingsFile { findings: Finding[] }

type JobRow = { uuid: string; status: string; notes: Record<string, any> };
/** The job holding a run's lesson review (`jobs` newest first, notes parsed). The review is its own job after Phase 2
 * (tapis_handoff --task eval), so a Phase 2 job's review is in its newest eval child; an eval job holds its own; runs
 * from before that evaluated inside Phase 2 and have no child, so they hold their own too. */
export function reviewJob(uuid: string, ownNotes: Record<string, any>, jobs: JobRow[]): { uuid: string; status?: string } {
  if (ownNotes.task === 'evaluate') return { uuid };
  const child = jobs.find((j) => j.notes.parent_job === uuid && j.notes.task === 'evaluate');
  return child ? { uuid: child.uuid, status: child.status } : { uuid };
}
export interface RevisionWeek { week: number; module_id: string; targets: RevisionTarget[]; requests: string[] }
export interface RevisionPlan { weeks: RevisionWeek[] }

export interface RoundResult { target: RevisionTarget; changed: boolean; files: string[]; error: string | null; notes: string }
export interface Round {
  round: number;
  job_uuid: string | null;
  created: string;
  history_dir: string;
  targets: RevisionTarget[];
  requests: string[];
  results: RoundResult[];
  scores_before: Record<string, number>;
  scores_after: Record<string, number>;
}

/** The educator's decision on one finding; `text` is the edited fix. */
export type Choice = { state: 'accepted' } | { state: 'dismissed' } | { state: 'edited'; text: string };

export const TARGET_WORDS: Record<RevisionTarget, string> = { slides: 'new slides', starter: 'new practice code', overview: 'a new overview' };

const clean = (s: string) => s.trim().slice(0, MAX_REQUEST_CHARS);

/**
 * The plan to submit: accepted/edited findings (never not_editable) plus each week's note.
 * `noteTargets` are the targets the teacher ticked for notes, used only when a week's findings give none.
 * Returns null when nothing is left to send.
 */
export function buildRevisionPlan(
  findings: Finding[],
  choices: Record<string, Choice | undefined>,
  notes: Record<string, string | undefined> = {},
  noteTargets: Record<string, RevisionTarget[] | undefined> = {}
): RevisionPlan | null {
  const weeks: RevisionWeek[] = [];
  const ids = [...new Set([...findings.map((f) => f.module_id), ...Object.keys(notes)])];
  for (const id of ids) {
    const mine = findings.filter((f) => f.module_id === id);
    const requests: string[] = [];
    const targets: RevisionTarget[] = [];
    for (const f of mine) {
      const c = choices[f.id];
      if (f.target === 'not_editable' || !c || c.state === 'dismissed') continue;
      const text = clean(c.state === 'edited' ? c.text : f.suggested_fix);
      if (!text) continue;
      requests.push(text);
      targets.push(f.target);
    }
    const note = clean(notes[id] ?? '');
    if (note) requests.push(note);
    const all = [...new Set(targets.length ? targets : note ? noteTargets[id] ?? [] : [])];
    if (!requests.length || !all.length) continue;
    const week = mine[0]?.week;
    if (week === undefined) continue; // a note for a module with no findings can't be placed
    weeks.push({ week, module_id: id, targets: all, requests: requests.slice(0, MAX_REQUESTS_PER_WEEK) });
  }
  return weeks.length ? { weeks: weeks.sort((a, b) => a.week - b.week) } : null;
}

export function rippleWarning(_week: number, laterWeeks: number[]): string | null {
  if (!laterWeeks.length) return null;
  const first = laterWeeks[0];
  const last = laterWeeks[laterWeeks.length - 1];
  const contiguous = last - first === laterWeeks.length - 1;
  const range = laterWeeks.length === 1 ? `Week ${first} was` : `Weeks ${contiguous ? `${first}-${last}` : laterWeeks.join(', ')} were`;
  return `${range} written assuming students saw this week's original lesson. ${laterWeeks.length === 1 ? 'It' : 'They'} won't be changed. Check ${laterWeeks.length === 1 ? 'it still makes' : 'they still make'} sense after this edit.`;
}
