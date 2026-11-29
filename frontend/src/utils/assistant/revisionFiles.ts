// Reads the revision files of a finished job (contract: dev/plans/module_revision_plan.md, "Files on disk").
import { fetchJobDetails, fetchJobOutputFileText, fetchJobStatus, fetchPhase2RerunStatus } from '../../services/tapis';
import type { FindingsFile, Round } from './revision';

async function runDirOf(token: string, uuid: string) {
  const job = await fetchJobDetails(token, uuid);
  const st = await fetchPhase2RerunStatus(token, job, (await fetchJobStatus(token, uuid)).status);
  return { job, runDir: st.runDir, finishedWeeks: st.finishedWeeks, reason: st.reason };
}

/** The findings of a run, or a plain-words `error` (e.g. the run had no evaluation). `weekNumbers` are all its
 * finished weeks, findings or not, for the warning about later weeks. */
export async function loadFindings(token: string, uuid: string): Promise<FindingsFile & { weekNumbers: number[]; error?: string }> {
  const { runDir, finishedWeeks, reason } = await runDirOf(token, uuid);
  if (!runDir) return { findings: [], weekNumbers: [], error: reason || 'This run has no finished output yet.' };
  const weekNumbers = finishedWeeks.map((w) => Number(/^Week_(\d+)/.exec(w)?.[1])).filter((n) => !Number.isNaN(n));
  try {
    const data = JSON.parse(await fetchJobOutputFileText(token, uuid, `${runDir}/exercises/evaluation/findings.json`));
    return { findings: Array.isArray(data.findings) ? data.findings : [], weekNumbers };
  } catch {
    return { findings: [], weekNumbers, error: 'This run has no lesson review. Its evaluation was probably switched off, or it did not finish.' };
  }
}

export interface WeekRevision { week: string; moduleId: string; rounds: Round[]; dir: string }

/** Revision logs of every finished week that has one; `dir` is the week folder relative to the job's output. */
export async function loadRevisions(token: string, uuid: string): Promise<{ weeks: WeekRevision[]; error?: string }> {
  const { runDir, finishedWeeks, reason } = await runDirOf(token, uuid);
  if (!runDir) return { weeks: [], error: reason || 'This job has no finished output yet.' };
  const weeks: WeekRevision[] = [];
  for (const w of finishedWeeks) {
    const [week, moduleId] = w.split('/');
    const dir = `${runDir}/exercises/${w}`;
    try {
      const data = JSON.parse(await fetchJobOutputFileText(token, uuid, `${dir}/${moduleId}_revision.json`));
      if (Array.isArray(data.rounds) && data.rounds.length) weeks.push({ week, moduleId, rounds: data.rounds, dir });
    } catch {
      // never revised
    }
  }
  return { weeks };
}
