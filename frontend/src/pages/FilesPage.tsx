import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Download, RefreshCw, Trash2, X } from 'lucide-react';
import { getStoredToken } from '../utils/storage';
import { parseJwt } from '../utils/jwt';
import { cleanTapisUsername } from '../utils/format';
import { fetchUserJobs, listSystemFiles, downloadSystemPath, type TapisFileItem } from '../services/tapis';
import { isUsableRoot, type FileRoot } from '../utils/fileGuard';
import { PageHeader, StatusBadge } from '../components/ui';
import { FileList } from '../components/files/FileList';
import { FilePreview } from '../components/files/FilePreview';
import { DeleteDialog, type DeleteTarget } from '../components/files/DeleteDialog';
import { ErrorNote, joinPath, safeCanDelete, safeCanDeleteRun } from '../components/files/helpers';
import { useScreenReport } from '../utils/assistant/screen';

const DEFAULT_SYSTEM = 'expanse-tapis-static';

type Root = FileRoot & { systemId: string; created?: string };

interface FilesPageProps {
  /** Open at this job's folder (from "Open in Files"). */
  initialJobUuid?: string;
}

export const FilesPage: React.FC<FilesPageProps> = ({ initialJobUuid }) => {
  const token = getStoredToken();
  const decoded = token ? parseJwt(token) : null;
  const username = cleanTapisUsername(decoded?.payload['tapis/username'] || (decoded?.payload.sub as string) || '');

  const [jobRoots, setJobRoots] = useState<Root[]>([]);
  const [rootsError, setRootsError] = useState<unknown>(null);
  const [rootPath, setRootPath] = useState<string>(''); // path of the selected root; '' = My files
  const [sub, setSub] = useState('');
  const [items, setItems] = useState<TapisFileItem[]>([]);
  const [isLoading, setIsLoading] = useState(false);
  const [listError, setListError] = useState<unknown>(null);
  const [preview, setPreview] = useState<TapisFileItem | null>(null);
  const [deleting, setDeleting] = useState<DeleteTarget | null>(null);
  const [notice, setNotice] = useState<{ ok: boolean; text: string } | null>(null);
  const [noticeErr, setNoticeErr] = useState<unknown>(null);

  const userRoot: Root | null = useMemo(
    () => (username ? { kind: 'user', label: 'My files', path: `users/${username}`, systemId: DEFAULT_SYSTEM } : null),
    [username]
  );

  const loadRoots = useCallback(async () => {
    if (!token) return;
    setRootsError(null);
    try {
      const jobs = await fetchUserJobs(token);
      setJobRoots(
        jobs
          .filter((j) => j.execSystemOutputDir)
          .map((j) => ({
            kind: 'job' as const,
            label: j.name,
            path: j.execSystemOutputDir!.replace(/^\/+|\/+$/g, ''),
            jobUuid: j.uuid,
            jobStatus: j.status,
            systemId: j.execSystemId || DEFAULT_SYSTEM,
            created: j.created,
          }))
          .filter(isUsableRoot) // custom output dirs (e.g. a shared folder) are never shown as runs
      );
    } catch (e) {
      setRootsError(e);
    }
  }, [token]);

  useEffect(() => {
    loadRoots();
  }, [loadRoots]);

  const roots = useMemo<Root[]>(() => (userRoot ? [userRoot, ...jobRoots] : jobRoots), [userRoot, jobRoots]);

  // Open at the requested job once its root is known; otherwise at My files
  useEffect(() => {
    const target = initialJobUuid && jobRoots.find((r) => r.jobUuid === initialJobUuid);
    if (target) {
      setRootPath(target.path);
      setSub('');
    }
  }, [initialJobUuid, jobRoots]);

  const root = roots.find((r) => r.path === rootPath) ?? userRoot ?? roots[0] ?? null;
  const fullPath = root ? joinPath(root.path, sub) : '';

  const load = useCallback(async () => {
    if (!token || !root) return;
    setIsLoading(true);
    setListError(null);
    try {
      const list = await listSystemFiles(token, root.systemId, fullPath);
      setItems([...list].sort((a, b) => (a.type === 'dir' ? 0 : 1) - (b.type === 'dir' ? 0 : 1) || a.name.localeCompare(b.name)));
    } catch (e) {
      setItems([]);
      setListError(e);
    } finally {
      setIsLoading(false);
    }
  }, [token, root, fullPath]);

  useEffect(() => {
    load();
  }, [load]);

  useEffect(() => setPreview(null), [fullPath]);

  const selectRoot = (r: Root) => {
    setRootPath(r.path);
    setSub('');
    setNotice(null);
    setNoticeErr(null);
  };

  const crumbs = sub.split('/').filter(Boolean);

  const download = async (item: TapisFileItem) => {
    if (!token || !root) return;
    setNotice(null);
    setNoticeErr(null);
    try {
      await downloadSystemPath(token, root.systemId, joinPath(fullPath, item.name), item.type === 'dir');
    } catch (e) {
      setNoticeErr(e);
    }
  };

  const openDelete = (t: DeleteTarget) => {
    setNotice(null);
    setNoticeErr(null);
    setDeleting(t);
  };

  const afterDelete = (text: string) => {
    setDeleting(null);
    setPreview(null);
    setNotice({ ok: true, text });
    load(); // never assume it worked: show what the server has now
  };

  const runGuard = root?.kind === 'job' ? safeCanDeleteRun(root) : null;
  const previewPath = preview ? joinPath(fullPath, preview.name) : '';

  useScreenReport('Files', { folder: fullPath, items: items.slice(0, 100).map((i) => ({ name: i.name, type: i.type, size: i.size })), previewing: preview?.name });

  return (
    <div className="page-container">
      <PageHeader
        title="Files"
        description="Look at, download or clean up your own files and the files your runs produced."
        actions={
          <button type="button" className="btn btn-secondary" onClick={() => { load(); loadRoots(); }} disabled={isLoading}>
            <RefreshCw size={14} className={isLoading ? 'spin' : undefined} aria-hidden="true" />
            <span>Refresh</span>
          </button>
        }
      />

      {!token || !username ? (
        <div role="alert" className="alert alert-error">Sign in to see your files.</div>
      ) : (
        <div className="grid-2" style={{ gridTemplateColumns: 'minmax(200px, 280px) 1fr', alignItems: 'start' }}>
          <nav className="card stack-sm" aria-label="Places" data-tour="files-places">
            <h2 className="section-title">Places</h2>
            {roots.map((r) => (
              <button
                key={r.path}
                type="button"
                className={`btn btn-sm ${r.path === root?.path ? 'btn-primary' : 'btn-secondary'}`}
                style={{ justifyContent: 'flex-start', flexWrap: 'wrap', textAlign: 'left' }}
                aria-current={r.path === root?.path ? 'true' : undefined}
                onClick={() => selectRoot(r)}
              >
                <span>{r.label}</span>
                {r.kind === 'job' && r.jobStatus && <StatusBadge status={r.jobStatus} />}
                {r.created && <span className="muted">{new Date(r.created).toLocaleDateString()}</span>}
              </button>
            ))}
            {roots.length === 1 && !rootsError && <p className="muted mb-0">Your runs will show up here.</p>}
            {rootsError != null && <ErrorNote err={rootsError} />}
          </nav>

          <section className="card stack" aria-label="Files" data-tour="files-list">
            <div className="breadcrumb-bar">
              <div className="breadcrumb-trail">
                <button type="button" className={`breadcrumb-btn ${crumbs.length === 0 ? 'is-current' : ''}`} onClick={() => setSub('')}>
                  {root?.label}
                </button>
                {crumbs.map((c, i) => (
                  <React.Fragment key={i}>
                    <span className="muted">/</span>
                    <button
                      type="button"
                      className={`breadcrumb-btn ${i === crumbs.length - 1 ? 'is-current' : ''}`}
                      onClick={() => setSub(crumbs.slice(0, i + 1).join('/'))}
                    >
                      {c}
                    </button>
                  </React.Fragment>
                ))}
              </div>
              {root?.kind === 'job' && sub === '' && (
                <button
                  type="button"
                  className="btn btn-sm btn-danger"
                  disabled={!runGuard?.ok}
                  title={runGuard && !runGuard.ok ? runGuard.reason : undefined}
                  onClick={() => openDelete({ path: root.path, name: root.label, isDir: true, root })}
                >
                  <Trash2 size={13} aria-hidden="true" />
                  <span>Delete this whole run</span>
                </button>
              )}
            </div>
            {runGuard && !runGuard.ok && sub === '' && <p className="muted mb-0">{runGuard.reason}</p>}

            {notice && <div role="status" className="alert alert-success">{notice.text}</div>}
            {noticeErr != null && <ErrorNote err={noticeErr} />}

            {listError != null ? (
              <ErrorNote err={listError} />
            ) : (
              <FileList
                items={items}
                isLoading={isLoading}
                error={null}
                loadingText="Loading files..."
                emptyText="This folder is empty."
                detailed
                onOpenFolder={(name) => setSub((p) => joinPath(p, name))}
                onOpenFile={setPreview}
                renderActions={(item) => {
                  const guard = safeCanDelete(joinPath(fullPath, item.name), roots);
                  const reason = guard.ok ? undefined : guard.reason;
                  return (
                    <div className="col-end">
                      <button type="button" className="btn btn-sm btn-secondary" aria-label={`Download ${item.name}${item.type === 'dir' ? ' as a zip' : ''}`} onClick={() => download(item)}>
                        <Download size={13} aria-hidden="true" />
                        <span>Download</span>
                      </button>
                      <span title={reason}>
                        <button
                          type="button"
                          className="btn btn-sm btn-danger"
                          aria-label={`Delete ${item.name}`}
                          disabled={!guard.ok}
                          onClick={() => openDelete({ path: joinPath(fullPath, item.name), name: item.name, isDir: item.type === 'dir' })}
                        >
                          <Trash2 size={13} aria-hidden="true" />
                          <span>Delete</span>
                        </button>
                        {reason && <span className="sr-only"> ({reason})</span>}
                      </span>
                    </div>
                  );
                }}
              />
            )}

            {preview && token && root && (
              <div className="inset-panel stack-sm">
                <div className="row-between">
                  <strong className="mono">{preview.name}</strong>
                  <div className="row">
                    <button type="button" className="btn btn-sm btn-secondary" onClick={() => download(preview)}>
                      <Download size={13} aria-hidden="true" />
                      <span>Download</span>
                    </button>
                    <button type="button" className="btn btn-sm btn-ghost" onClick={() => setPreview(null)} aria-label="Close preview">
                      <X size={13} aria-hidden="true" />
                    </button>
                  </div>
                </div>
                <FilePreview token={token} systemId={root.systemId} path={previewPath} name={preview.name} />
              </div>
            )}
          </section>
        </div>
      )}

      {deleting && token && root && (
        <DeleteDialog
          token={token}
          systemId={root.systemId}
          target={deleting}
          roots={roots}
          onClose={() => setDeleting(null)}
          onDone={afterDelete}
        />
      )}
    </div>
  );
};
