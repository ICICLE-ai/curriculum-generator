import React, { useEffect, useState } from 'react';
import { Download } from 'lucide-react';
import { downloadJobArtifact, type TapisJob } from '../../services/tapis';
import { loadStudentPacks } from '../../utils/studentPacksLoad';
import type { StudentPack } from '../../utils/studentPacks';
import { formatBytes } from '../../utils/format';

type Kind = 'student' | 'teacher';

export const StudentPacksCard: React.FC<{ jobUuid: string; job: TapisJob | null; token: string | null; onLoaded?: (packs: StudentPack[]) => void }> = ({ jobUuid, job, token, onLoaded }) => {
  const [packs, setPacks] = useState<StudentPack[]>([]);
  const [message, setMessage] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState<string | null>(null); // key of the pack being fetched, or 'all-student' / 'all-teacher'
  const [received, setReceived] = useState(0);
  const [failed, setFailed] = useState<string | null>(null);

  useEffect(() => {
    if (!token) return;
    let cancelled = false;
    setLoading(true);
    loadStudentPacks(token, jobUuid).then((r) => {
      if (cancelled) return;
      setPacks(r.packs);
      setMessage(r.error ?? null);
      setLoading(false);
      onLoaded?.(r.packs);
    });
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token, jobUuid]);

  const get = async (key: string, items: Array<{ p: StudentPack; kind: Kind }>) => {
    setFailed(null);
    setBusy(key);
    try {
      for (const { p, kind } of items) {
        setReceived(0);
        await downloadJobArtifact(token!, jobUuid, p[kind].path, job, false, setReceived);
      }
    } catch (e) {
      setFailed(e instanceof Error ? e.message : 'File not available');
    } finally {
      setBusy(null);
    }
  };
  const progress = `Downloading...${received ? ` ${formatBytes(received)}` : ''}`;
  const btn = (p: StudentPack, kind: Kind, idle: string) => {
    const key = `${p.moduleId}/${kind}`;
    return (
      <button type="button" className="btn btn-sm btn-secondary" disabled={busy !== null}
        aria-label={`Download ${kind} pack for week ${p.week}, ${p.title}`} onClick={() => get(key, [{ p, kind }])}>
        <Download size={13} aria-hidden="true" />
        <span>{busy === key ? progress : `${idle} (${formatBytes(p[kind].bytes)})`}</span>
      </button>
    );
  };

  return (
    <section className="card stack" data-tour="student-packs">
      <div className="card-header mb-0">
        <div>
          <h2 className="section-title">Student packs</h2>
          <p className="card-subtitle">One zip per week that students can unzip and run. The teacher pack adds the solution.</p>
        </div>
        {packs.length > 0 && (
          <div className="row">
            {(['student', 'teacher'] as Kind[]).map((kind) => (
              <button key={kind} type="button" className="btn btn-sm btn-secondary" disabled={busy !== null}
                onClick={() => get(`all-${kind}`, packs.map((p) => ({ p, kind })))}>
                <Download size={13} aria-hidden="true" />
                <span>{busy === `all-${kind}` ? progress : kind === 'student' ? 'All student packs' : 'All teacher packs'}</span>
              </button>
            ))}
          </div>
        )}
      </div>
      {failed && <div role="alert" className="alert alert-error">Could not download: {failed}</div>}
      {loading ? (
        <p className="muted">Loading student packs...</p>
      ) : !packs.length ? (
        <div className="empty-state">{message}</div>
      ) : (
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th scope="col">Module</th>
                <th scope="col" className="col-right"><span className="sr-only">Downloads</span></th>
              </tr>
            </thead>
            <tbody>
              {packs.map((p) => (
                <tr key={`${p.week}/${p.moduleId}`}>
                  <td>{p.title} <span className="muted">Week {p.week}</span></td>
                  <td className="col-right"><div className="col-end">{btn(p, 'student', 'Student pack')}{btn(p, 'teacher', 'Teacher pack (with solution)')}</div></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
};
