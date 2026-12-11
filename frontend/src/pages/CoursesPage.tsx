import React, { useCallback, useEffect, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { fetchUserJobs, parseJobJson, type TapisJob } from '../services/tapis';
import { getStoredToken } from '../utils/storage';
import { PageHeader, StatusBadge } from '../components/ui';
import { ArtifactsCard } from '../components/assistant/ArtifactsCard';
import type { StudentPack } from '../utils/studentPacks';
import { useScreenReport } from '../utils/assistant/screen';

/** What kind of course job this is: Phase 2 (auto, rerun or from an archive), a revision, or neither. */
const kindOf = (j: TapisJob): 'Course' | 'Revision' | null => {
  const n = parseJobJson(j.notes);
  if (n.rerun === 'phase3') return 'Revision';
  return n.auto_phase2 || n.rerun === 'phase2' || n.content_bank_archive ? 'Course' : null;
};

export const CoursesPage: React.FC<{ onOpenFiles: (jobUuid: string) => void }> = ({ onOpenFiles }) => {
  const token = getStoredToken();
  const [courses, setCourses] = useState<TapisJob[]>([]);
  const [reviews, setReviews] = useState<Record<string, string>>({}); // course uuid -> status of its newest lesson review job
  const [selected, setSelected] = useState('');
  const [packs, setPacks] = useState<StudentPack[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!token) return;
    setLoading(true);
    setError(null);
    try {
      // shortcut: only the latest 200 jobs are searched; page through /jobs/list if older courses go missing
      const jobs = await fetchUserJobs(token, 200);
      const done = jobs.filter((j) => j.status === 'FINISHED' && kindOf(j));
      const byParent: Record<string, string> = {};
      for (const j of jobs) {
        const n = parseJobJson(j.notes);
        if (n.task === 'evaluate' && n.parent_job && !byParent[n.parent_job]) byParent[n.parent_job] = j.status;
      }
      setCourses(done);
      setReviews(byParent);
      setSelected((s) => s || done[0]?.uuid || '');
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not load your runs.');
    } finally {
      setLoading(false);
    }
  }, [token]);
  useEffect(() => {
    load();
  }, [load]);

  const parentName = (j: TapisJob) => parseJobJson(j.notes).parent_name || parseJobJson(j.notes).content_bank_archive || '—';
  useScreenReport('Courses', { courses: courses.map((j) => ({ name: j.name, kind: kindOf(j), from: parentName(j), finished: j.ended, review: reviews[j.uuid] ?? 'none' })), selected, studentPacks: packs.map((p) => `Week ${p.week}: ${p.title}`) });

  return (
    <div className="page-container">
      <PageHeader
        title="Courses"
        description="Finished courses and revisions, and their files."
        actions={
          <button type="button" className="btn btn-secondary" onClick={load} disabled={loading}>
            <RefreshCw size={14} className={loading ? 'spin' : undefined} aria-hidden="true" />
            <span>Refresh</span>
          </button>
        }
      />

      <section className="card" data-tour="courses-list">
        {error ? (
          <div role="alert" className="alert alert-error">{error}</div>
        ) : loading && !courses.length ? (
          <p className="muted">Loading courses...</p>
        ) : !courses.length ? (
          <div className="empty-state">No finished courses or revisions yet.</div>
        ) : (
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Run</th>
                  <th scope="col">Type</th>
                  <th scope="col">From</th>
                  <th scope="col">Finished</th>
                  <th scope="col">Lesson review</th>
                  <th scope="col" className="col-right"><span className="sr-only">Action</span></th>
                </tr>
              </thead>
              <tbody>
                {courses.map((j) => (
                  <tr key={j.uuid} aria-selected={j.uuid === selected}>
                    <td className="mono">{j.name}</td>
                    <td>{kindOf(j)}</td>
                    <td className="muted mono">{parentName(j)}</td>
                    <td className="muted">{j.ended ? new Date(j.ended).toLocaleString() : '—'}</td>
                    <td>{reviews[j.uuid] ? <StatusBadge status={reviews[j.uuid]} /> : <span className="muted">—</span>}</td>
                    <td className="col-right">
                      <button
                        type="button"
                        className={`btn btn-sm ${j.uuid === selected ? 'btn-primary' : 'btn-secondary'}`}
                        onClick={() => setSelected(j.uuid)}
                        aria-pressed={j.uuid === selected}
                      >
                        View
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {selected && (
        <div className="stack" data-tour="courses-files">
          <ArtifactsCard key={selected} jobUuid={selected} onOpenFiles={onOpenFiles} onPacks={setPacks} />
        </div>
      )}
    </div>
  );
};
