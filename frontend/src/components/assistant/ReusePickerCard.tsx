import React, { useEffect, useState } from 'react';
import { History } from 'lucide-react';
import { fetchJobDetails, fetchSystemRootDir, fetchUserJobs, listSystemFiles, parseJobJson, readSystemFile, type TapisJob } from '../../services/tapis';
import { clearReuse, phase1Settings, setReuse } from '../../utils/assistant/draft';
import type { CurriculumAgent } from '../../utils/assistant/types';
import { useSession } from './session';

/** Finished runs that analysed their images themselves: not a follow-up job (Phase 2, rerun, review, revision,
 * reuse) or a dataset preparation, which all carry notes saying so. */
const didPhase1 = (j: TapisJob) => {
  const n = parseJobJson(j.notes);
  return j.status === 'FINISHED' && !n.parent_job && !n.task && !n.rerun && !n.content_bank_archive;
};

// Picks an earlier run whose analysed images (Phase 1) a new course reuses; only this card sets draft.reuseFrom
export const ReusePickerCard: React.FC<{ agent: CurriculumAgent }> = ({ agent }) => {
  const { token } = useSession();
  const [runs, setRuns] = useState<TapisJob[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [checking, setChecking] = useState<string | null>(null);

  useEffect(() => {
    if (!token) return;
    fetchUserJobs(token, 200).then((jobs) => setRuns(jobs.filter(didPhase1)), (e) => setError(String(e?.message || e)));
  }, [token]);

  const pick = async (job: TapisJob) => {
    if (!token) return;
    setChecking(job.uuid);
    setError(null);
    try {
      const details = await fetchJobDetails(token, job.uuid);
      const systemId = details.execSystemId || 'expanse-tapis-static';
      const root = await fetchSystemRootDir(token, systemId);
      const jobDir = (details.execSystemExecDir || `/jobs/${job.uuid}`).replace(/^\/+|\/+$/g, '');
      // Scratch is purged after a while; a run whose folder is gone can't be reused
      if (!(await listSystemFiles(token, systemId, `${jobDir}/outputs`).catch(() => [])).length) {
        throw new Error(`The files of "${job.name}" are no longer on the cluster. Pick another run.`);
      }
      const config = parseJobJson(details.parameterSet).appArgs?.find((a: { name?: string }) => a.name === 'config_file')?.arg as string | undefined;
      if (!config || !root || !config.startsWith(root)) throw new Error(`Could not find the settings file of "${job.name}".`);
      const yaml = await (await readSystemFile(token, systemId, config.slice(root.length))).blob.text().catch(() => '');
      if (!yaml) throw new Error(`The settings file of "${job.name}" is gone, so its image analysis can't be matched. Pick another run.`);
      agent.editDraft(
        (d) => setReuse(d, { jobUuid: job.uuid, name: job.name, path: `${root}${jobDir}` }, phase1Settings(yaml)),
        `Reusing the analysed images of "${job.name}" (no new image analysis)`
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setChecking(null);
    }
  };

  const chosen = agent.state.draft.reuseFrom;
  return (
    <div className="stack-sm">
      <strong>Reuse the images of an earlier run</strong>
      <p className="muted mb-0">The new course skips the image analysis and starts writing lessons straight away, from that run's results.</p>
      {error && <div role="alert" className="alert alert-error">{error}</div>}
      {!runs && !error && <p className="muted mb-0">Looking for your finished runs...</p>}
      {runs?.length === 0 && <p className="muted mb-0">No finished runs to reuse yet.</p>}
      <div className="pill-list">
        {runs?.map((j) => (
          <button
            key={j.uuid}
            type="button"
            className={`pill ${chosen?.jobUuid === j.uuid ? 'is-selected' : ''}`}
            onClick={() => pick(j)}
            disabled={checking !== null}
          >
            <History size={14} aria-hidden="true" />
            <span>{checking === j.uuid ? 'Checking...' : j.name}</span>
            {j.ended && <span className="pill-tag">{new Date(j.ended).toLocaleDateString()}</span>}
          </button>
        ))}
      </div>
      {chosen && (
        <div>
          <button
            type="button"
            className="btn btn-sm btn-ghost"
            onClick={() => agent.editDraft(clearReuse, `Stopped reusing "${chosen.name}"; the run will analyse the images again`)}
          >
            Don't reuse, analyse the images again
          </button>
        </div>
      )}
    </div>
  );
};
