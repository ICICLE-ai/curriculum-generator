import React, { useEffect, useState } from 'react';
import { downloadJobArtifact } from '../../services/tapis';
import { loadRevisions, type WeekRevision } from '../../utils/assistant/revisionFiles';
import { useJob } from './session';

// Metric key -> plain name; only these few are shown
const METRICS: Array<[string, string]> = [
  ['rubric.level_fit', "Fits the students' level"],
  ['rubric.objective_assessment_alignment', 'Quiz matches the goals'],
  ['sim.overall.gain', 'Simulated student learning gain'],
];
const fmt = (v: number | undefined) => (v === undefined ? 'n/a' : String(Math.round(v * 100) / 100));
const targetWord = (t: string) => (t === 'starter' ? 'practice code' : t === 'overview' ? 'overview' : 'slides');

export const RevisionResultCard: React.FC<{ jobUuid: string; onOpenFiles?: (jobUuid: string) => void }> = ({ jobUuid, onOpenFiles }) => {
  const { token, job } = useJob(jobUuid);
  const [weeks, setWeeks] = useState<WeekRevision[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!token) return;
    loadRevisions(token, jobUuid).then(
      (r) => (r.error ? setError(r.error) : setWeeks(r.weeks)),
      (e) => setError(e instanceof Error ? e.message : 'Could not read the revision results.')
    );
  }, [token, jobUuid]);

  // Full path from the output root: a bare file name would also match the copy under history/
  const download = (path: string) =>
    downloadJobArtifact(token!, jobUuid, path, job).catch((e) => alert(`Could not download ${path.split('/').pop()}: ${e instanceof Error ? e.message : 'File not available'}`));

  if (error) return <p role="alert" className="text-danger mb-0">{error}</p>;
  if (!weeks) return <p className="muted mb-0">Reading the results...</p>;
  if (!weeks.length) return <p className="muted mb-0">No revised weeks were found in this job.</p>;

  return (
    <div className="stack-sm">
      <strong>What changed</strong>
      {weeks.map((w) => {
        const r = w.rounds[w.rounds.length - 1];
        const files = r.results.filter((x) => x.changed).flatMap((x) => x.files);
        const shown = METRICS.filter(([k]) => k in r.scores_before || k in r.scores_after);
        return (
          <section key={w.dir} className="stack-sm" aria-label={w.week.replace('_', ' ')}>
            <strong>{w.week.replace('_', ' ')}</strong>
            <ul className="assistant-list">
              {r.results.map((x) => (
                <li key={x.target}>
                  {x.error ? (
                    <span className="text-danger">Could not change the {targetWord(x.target)}: {x.error}</span>
                  ) : (
                    <>{x.changed ? 'Changed' : 'Unchanged'}: {targetWord(x.target)}. {x.notes}</>
                  )}
                </li>
              ))}
            </ul>
            {shown.length > 0 && (
              <table className="data-table">
                <caption className="sr-only">Scores before and after</caption>
                <thead><tr><th scope="col">Measure</th><th scope="col">Before</th><th scope="col">After</th></tr></thead>
                <tbody>
                  {shown.map(([k, label]) => (
                    <tr key={k}><th scope="row">{label}</th><td>{fmt(r.scores_before[k])}</td><td>{fmt(r.scores_after[k])}</td></tr>
                  ))}
                </tbody>
              </table>
            )}
            {files.length > 0 && (
              <div className="row-wrap">
                {files.map((f) => <button key={f} type="button" className="btn btn-sm btn-secondary" onClick={() => download(`${w.dir}/${f}`)}>New: {f}</button>)}
                {files.map((f) => <button key={`h-${f}`} type="button" className="btn btn-sm btn-secondary" onClick={() => download(`${w.dir}/${r.history_dir}/${f}`)}>Before: {f}</button>)}
              </div>
            )}
          </section>
        );
      })}
      {onOpenFiles && <button type="button" className="btn btn-sm btn-secondary" onClick={() => onOpenFiles(jobUuid)}>See all files</button>}
    </div>
  );
};
