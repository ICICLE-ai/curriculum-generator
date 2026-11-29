import React, { useEffect, useState } from 'react';
import { Dialog } from '../ui';
import { deleteSystemPath, folderSummary, listSystemFiles, type FolderSummary } from '../../services/tapis';
import { formatBytes } from '../../utils/format';
import type { FileRoot } from '../../utils/fileGuard';
import { ErrorNote, joinPath, safeCanDelete, safeCanDeleteRun, safeWarning } from './helpers';

export interface DeleteTarget {
  path: string; // full path relative to the system root
  name: string; // what the user types to confirm for folders and runs
  isDir: boolean;
  root?: FileRoot; // set for "Delete this whole run": empties the job's output folder
}

interface Props {
  token: string;
  systemId: string;
  target: DeleteTarget;
  roots: FileRoot[];
  onClose: () => void;
  /** Called after the delete finished; the page reloads the listing from the server. */
  onDone: (message: string) => void;
}

export const DeleteDialog: React.FC<Props> = ({ token, systemId, target, roots, onClose, onDone }) => {
  const isRun = !!target.root;
  const needsTyping = target.isDir || isRun;
  const [summary, setSummary] = useState<FolderSummary | null>(null);
  const [summaryFailed, setSummaryFailed] = useState(false);
  const [typed, setTyped] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const warning = safeWarning(target.path, roots);

  useEffect(() => {
    if (!needsTyping) return;
    let cancelled = false;
    folderSummary(token, systemId, target.path).then(
      (s) => !cancelled && setSummary(s),
      (e) => { console.error('Files page:', e); if (!cancelled) setSummaryFailed(true); }
    );
    return () => { cancelled = true; };
  }, [token, systemId, target.path, needsTyping]);

  const confirm = async () => {
    setBusy(true);
    setError(null);
    try {
      // Checked right before sending, against the current roots (job statuses may have changed since the page loaded)
      const recheck = isRun ? safeCanDeleteRun(target.root!) : safeCanDelete(target.path, roots);
      if (!recheck.ok) throw new Error(recheck.reason);
      const paths = isRun
        ? (await listSystemFiles(token, systemId, target.path)).map((i) => joinPath(target.path, i.name))
        : [target.path];
      for (const p of paths) {
        const g = safeCanDelete(p, roots);
        if (!g.ok) throw new Error(g.reason);
        await deleteSystemPath(token, systemId, p);
      }
      onDone(isRun ? `Deleted everything in "${target.name}".` : `Deleted "${target.name}".`);
    } catch (e) {
      console.error('Files page:', e);
      setError(e);
      setBusy(false);
    }
  };

  const noun = isRun ? 'run' : target.isDir ? 'folder' : 'file';
  return (
    <Dialog
      title={isRun ? 'Delete this whole run' : `Delete ${noun}`}
      onClose={onClose}
      busy={busy}
      footer={
        <>
          <button type="button" className="btn btn-secondary" onClick={onClose} disabled={busy}>Cancel</button>
          <button
            type="button"
            className="btn btn-danger"
            onClick={confirm}
            disabled={busy || (needsTyping && typed !== target.name)}
          >
            {busy ? 'Deleting...' : isRun ? 'Delete everything in this run' : `Delete ${noun}`}
          </button>
        </>
      }
    >
      <div className="stack-sm">
        <p className="mb-0">
          {isRun
            ? <>This permanently deletes every file this run produced: <strong>{target.name}</strong>. The run will still be listed, but its files will be gone.</>
            : <>This permanently deletes the {noun} <strong>{target.name}</strong>. It can not be undone.</>}
        </p>
        {needsTyping && (
          <p className="muted mb-0">
            {summary
              ? `It holds ${summary.capped ? 'more than ' : ''}${summary.files.toLocaleString()} file${summary.files === 1 ? '' : 's'} (${summary.capped ? 'at least ' : ''}${formatBytes(summary.bytes)}).`
              : summaryFailed ? 'Could not count what is inside.' : 'Counting what is inside...'}
          </p>
        )}
        {warning && <div className="alert alert-warning">{warning}</div>}
        {needsTyping && (
          <div className="form-group">
            <label htmlFor="files-confirm-name" className="form-label">Type <strong>{target.name}</strong> to confirm</label>
            <input id="files-confirm-name" type="text" value={typed} onChange={(e) => setTyped(e.target.value)} autoComplete="off" disabled={busy} />
          </div>
        )}
        {error != null && <ErrorNote err={error} />}
      </div>
    </Dialog>
  );
};
