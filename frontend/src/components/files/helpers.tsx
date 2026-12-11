import React from 'react';
import { canDelete, canDeleteRun, deleteWarning, type FileRoot, type GuardResult } from '../../utils/fileGuard';

/** Plain-words version of a failure; the raw message stays in the console and a collapsible. */
export function friendlyError(err: unknown): string {
  const raw = err instanceof Error ? err.message : String(err);
  console.error('Files page:', err);
  if (/not implemented/i.test(raw)) return 'This is not available yet.';
  if (/denied|credentials|401|403/i.test(raw)) return 'You do not have access to that, or your sign-in has expired. Sign in again and retry.';
  if (/not found|404/i.test(raw)) return 'That file or folder is no longer there.';
  return 'Something went wrong while talking to the cluster. Please try again in a moment.';
}

export const ErrorNote: React.FC<{ err: unknown }> = ({ err }) => (
  <div role="alert" className="alert alert-error alert-col">
    <span>{friendlyError(err)}</span>
    <details>
      <summary>Technical details</summary>
      <span className="mono">{err instanceof Error ? err.message : String(err)}</span>
    </details>
  </div>
);

// The guard may throw while it is a stub or on bad input: treat that as "not allowed", never as "allowed".
const guarded = (f: () => GuardResult): GuardResult => {
  try { return f(); } catch { return { ok: false, reason: 'Deleting is not available right now.' }; }
};
export const safeCanDelete = (path: string, roots: FileRoot[]) => guarded(() => canDelete(path, roots));
export const safeCanDeleteRun = (root: FileRoot) => guarded(() => canDeleteRun(root));
export const safeWarning = (path: string, roots: FileRoot[]): string | null => {
  try { return deleteWarning(path, roots); } catch { return null; }
};

export const joinPath = (...parts: string[]) => parts.filter(Boolean).join('/');
