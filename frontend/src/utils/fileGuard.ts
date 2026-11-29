// What the Files page may show and delete (dev/plans/file_browser_plan.md, "Delete rules"). Pure: no service imports,
// so fileGuard.check.ts runs under plain node. Every delete in the app goes through canDelete first.
// shortcut: a guard against mistakes on the shared expanse-tapis-static account, not access control; per-user
// isolation (per-user systems or an ownership-checking proxy) is planned separately.

/** A top-level place the user may browse: their own folder, or one of their own jobs' output folders. */
export interface FileRoot {
  kind: 'user' | 'job';
  label: string; // shown in the UI: "My files", or the job name
  path: string; // Tapis path relative to the system root, normalized, e.g. "users/jdoe" or "jobs/<uuid>"
  jobUuid?: string;
  jobStatus?: string; // Tapis status; anything not FINISHED/FAILED/CANCELLED makes the whole root read-only
}

export type GuardResult = { ok: true } | { ok: false; reason: string };

// Same names as TAPIS_*_DIR in services/tapis/files.ts (not imported, so this file stays pure).
const PROTECTED_DIRS = ['smart_curriculum_designer_configs', 'smart_curriculum_designer_datasets', 'smart_curriculum_designer_archives'];
const DONE = ['FINISHED', 'FAILED', 'CANCELLED'];

/** "a//b/./c/" -> "a/b/c"; null for anything with "..", a backslash, a NUL or an empty result. */
export function normalizePath(path: string): string | null {
  if (path.includes('\\') || path.includes('\0')) return null;
  const segs = path.split('/').filter((s) => s !== '' && s !== '.');
  if (segs.includes('..') || segs.length === 0) return null;
  return segs.join('/');
}

/** A job root is trusted only if its path names the job's own UUID: the Submit page lets anyone type an output dir,
 * and "/users/jdoe" or a folder shared by several jobs must never become a deletable "run". */
export function isUsableRoot(r: FileRoot): boolean {
  const rp = normalizePath(r.path);
  if (!rp) return false;
  return r.kind === 'user' || Boolean(r.jobUuid && rp.split('/').includes(r.jobUuid));
}

/** The root that contains `path` (the root itself counts), or null. */
export function rootOf(path: string, roots: FileRoot[]): FileRoot | null {
  const p = normalizePath(path);
  if (!p) return null;
  let best: FileRoot | null = null;
  for (const r of roots.filter(isUsableRoot)) {
    const rp = normalizePath(r.path);
    if (rp && (p === rp || p.startsWith(`${rp}/`)) && (!best || rp.length > best.path.length)) best = { ...r, path: rp };
  }
  return best;
}

/** Whether `path` may be deleted: strictly inside a root, not a protected folder, not inside an unfinished job. */
export function canDelete(path: string, roots: FileRoot[]): GuardResult {
  const p = normalizePath(path);
  if (!p) return { ok: false, reason: 'This is not a valid location.' };
  const root = rootOf(p, roots);
  if (!root) return { ok: false, reason: 'This is outside your own files and runs, so it cannot be deleted here.' };
  if (p === root.path) {
    return { ok: false, reason: root.kind === 'job' ? 'This is the run itself. Use "Delete this whole run" to clear it.' : 'This is your main folder and cannot be deleted.' };
  }
  if (root.kind === 'job' && !DONE.includes(root.jobStatus ?? '')) {
    return { ok: false, reason: 'This run has not finished yet. Wait for it to finish or cancel it first.' };
  }
  if (root.kind === 'user' && PROTECTED_DIRS.some((d) => p === `${root.path}/${d}`)) {
    return { ok: false, reason: 'This is a folder the app relies on, so it cannot be deleted. You can delete what is inside it.' };
  }
  return { ok: true };
}

/** Whether a whole job root may be emptied ("Delete this whole run"): only a finished, failed or cancelled job. */
export function canDeleteRun(root: FileRoot): GuardResult {
  if (root.kind !== 'job') return { ok: false, reason: 'Only a run can be deleted this way.' };
  if (!isUsableRoot(root)) return { ok: false, reason: 'This run saved its files in a custom folder, so it cannot be deleted here.' };
  if (!DONE.includes(root.jobStatus ?? '')) return { ok: false, reason: 'This run has not finished yet. Wait for it to finish or cancel it first.' };
  return { ok: true };
}

/** Plain-words warning for the delete dialog (e.g. deleting a dataset or config saved runs refer to), or null. */
export function deleteWarning(path: string, roots: FileRoot[]): string | null {
  const p = normalizePath(path);
  const root = p && rootOf(p, roots);
  if (!p || !root || root.kind !== 'user') return null;
  if (p.startsWith(`${root.path}/${PROTECTED_DIRS[1]}/`)) return 'Saved courses that use this photo set will not run again.';
  if (p.startsWith(`${root.path}/${PROTECTED_DIRS[0]}/`)) return 'Saved courses that use this setup file will not run again.';
  return null;
}
