// Reads the revision files of a finished job (contract: dev/plans/module_revision_plan.md, "Files on disk").
import { fetchJobDetails, fetchJobOutputFileText, fetchJobStatus, fetchPhase2RerunStatus, fetchUserJobs, parseJobJson } from '../../services/tapis';
import { reviewJob, type FindingsFile, type Round } from './revision';

async function runDirOf(token: string, uuid: string) {
  const job = await fetchJobDetails(token, uuid);
  const st = await fetchPhase2RerunStatus(token, job, (await fetchJobStatus(token, uuid)).status);
  return { job, runDir: st.runDir, finishedWeeks: st.finishedWeeks, reason: st.reason };
}

/** The findings of a run, or a plain-words `error` (e.g. its review is still running). `weekNumbers` are all its
 * finished weeks, findings or not, for the warning about later weeks. `reviewUuid` is the job they were read from (the
 * run's eval job when it has one): revisions start from that job, whose folder holds the weeks and the findings. */
export async function loadFindings(token: string, runUuid: string): Promise<FindingsFile & { weekNumbers: number[]; reviewUuid: string; error?: string }> {
  const own = parseJobJson((await fetchJobDetails(token, runUuid)).notes);
  const jobs = own.task === 'evaluate' ? [] : (await fetchUserJobs(token, 200)).map((j) => ({ uuid: j.uuid, status: j.status, notes: parseJobJson(j.notes) }));
  const review = reviewJob(runUuid, own, jobs);
  const uuid = review.uuid;
  if (review.status && review.status !== 'FINISHED') {
    const error = ['FAILED', 'CANCELLED'].includes(review.status)
      ? `The lesson review job ended without finishing (${review.status.toLowerCase()}). The lessons themselves are fine.`
      : 'The lesson review is still running. The findings will be ready when it finishes.';
    return { findings: [], weekNumbers: [], reviewUuid: uuid, error };
  }
  const { runDir, finishedWeeks, reason } = await runDirOf(token, uuid);
  if (!runDir) return { findings: [], weekNumbers: [], reviewUuid: uuid, error: reason || 'This run has no finished output yet.' };
  const weekNumbers = finishedWeeks.map((w) => Number(/^Week_(\d+)/.exec(w)?.[1])).filter((n) => !Number.isNaN(n));
  try {
    const data = JSON.parse(await fetchJobOutputFileText(token, uuid, `${runDir}/exercises/evaluation/findings.json`));
    return { findings: Array.isArray(data.findings) ? data.findings : [], weekNumbers, reviewUuid: uuid };
  } catch {
    return { findings: [], weekNumbers, reviewUuid: uuid, error: 'This run has no lesson review. Its review job may not have finished.' };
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
