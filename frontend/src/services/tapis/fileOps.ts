import { getTapisApiUrl, getTapisHeaders } from './client';
import { normalizePath } from '../../utils/fileGuard';

// Tapis Files calls for the Files page (dev/plans/file_browser_plan.md). Paths are relative to the system root, as
// listSystemFiles takes them. Callers check utils/fileGuard.canDelete before deleteSystemPath; it checks again.

export interface FilePreviewData {
  blob: Blob;
  truncated: boolean; // the file is larger than maxBytes and only its start was read
}

export interface FolderSummary {
  files: number;
  bytes: number;
  capped: boolean; // stopped counting at the cap; the real numbers are larger
}

// Tapis v3 Files API notes (checked 2026-11-29):
// - DELETE /v3/files/ops/{system}/{path}: "Delete a file or folder" (openapi-files FilesAPI.yaml; tapis.readthedocs.io
//   technical/files.html). Neither says outright that folders go recursively (the docs imply it), so callers confirm.
// - GET /v3/files/content/{system}/{path}: the readthedocs page lists startByte/count/zip; the OpenAPI spec lists only a
//   `range` header, `more` and `zip`. Unconfirmed which the server honours: send startByte/count and also cut the blob
//   to maxBytes here, so a server that ignores them still gives a correct (just larger) download.
// - zip=true zips a folder; no size limit documented. Refused when rootDir+path would be the whole host.
// - GET /v3/files/ops listing: limit (default 1000, no max documented), offset, recurse (default false; max depth 20).
//   Source: https://github.com/tapis-project/openapi-files and https://tapis.readthedocs.io/en/latest/technical/files.html
//   recurse is in the spec but not in the readthedocs parameter list; if a server ignored it, folderSummary would count
//   only the top level (shortcut: no breadth-first fallback, add one if that shows up in testing).

const urlFor = (kind: 'ops' | 'content', systemId: string, path: string) =>
  getTapisApiUrl(`/v3/files/${kind}/${encodeURIComponent(systemId)}/${path.split('/').map(encodeURIComponent).join('/')}`);

async function fail(resp: Response, what: string): Promise<never> {
  if (resp.status === 401 || resp.status === 403) throw new Error(`You do not have access to ${what} (${resp.status}).`);
  if (resp.status === 404) throw new Error(`${what} was not found (404). It may already be gone.`);
  const errText = await resp.text().catch(() => '');
  throw new Error(`Could not ${what} (${resp.status}): ${errText.slice(0, 200)}`);
}

function safePath(path: string): string {
  const p = normalizePath(path);
  if (!p) throw new Error('That is not a valid location.');
  return p;
}

/** Deletes a file or a whole folder. Throws with a plain message on failure. */
export async function deleteSystemPath(token: string, systemId: string, path: string): Promise<void> {
  const p = safePath(path);
  if (!p.includes('/')) throw new Error('Refusing to delete a top-level folder.');
  const resp = await fetch(urlFor('ops', systemId, p), { method: 'DELETE', headers: getTapisHeaders(token) });
  if (!resp.ok) await fail(resp, `delete ${p}`);
}

/** The first `maxBytes` of a file (default 1 MB). */
export async function readSystemFile(token: string, systemId: string, path: string, maxBytes = 1_000_000): Promise<FilePreviewData> {
  const p = safePath(path);
  // one extra byte tells us whether the file was cut
  const resp = await fetch(`${urlFor('content', systemId, p)}?startByte=0&count=${maxBytes + 1}`, { headers: { 'X-Tapis-Token': token.trim() } });
  if (!resp.ok) await fail(resp, `open ${p}`);
  const blob = await resp.blob();
  return blob.size > maxBytes ? { blob: blob.slice(0, maxBytes), truncated: true } : { blob, truncated: false };
}

/** Saves a file, or a folder as a .zip, through the browser. */
export async function downloadSystemPath(token: string, systemId: string, path: string, isDir: boolean): Promise<void> {
  const p = safePath(path);
  const resp = await fetch(`${urlFor('content', systemId, p)}${isDir ? '?zip=true' : ''}`, { headers: { 'X-Tapis-Token': token.trim() } });
  if (!resp.ok) await fail(resp, `download ${p}`);
  const blob = await resp.blob();
  const name = p.split('/').pop() || 'download';
  const downloadUrl = window.URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = downloadUrl;
  a.download = isDir ? `${name}.zip` : name;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  setTimeout(() => window.URL.revokeObjectURL(downloadUrl), 60_000);
}

/** Recursive file count and size of a folder for the delete dialog, counting at most `cap` entries. */
export async function folderSummary(token: string, systemId: string, path: string, cap = 5000): Promise<FolderSummary> {
  const p = safePath(path);
  const limit = 1000;
  const out: FolderSummary = { files: 0, bytes: 0, capped: false };
  for (let seen = 0; ; ) {
    const resp = await fetch(`${urlFor('ops', systemId, p)}?recurse=true&limit=${limit}&offset=${seen}`, { headers: getTapisHeaders(token) });
    if (!resp.ok) await fail(resp, `list ${p}`);
    const items: { type?: string; size?: number }[] = (await resp.json()).result || [];
    for (const f of items) {
      if (seen >= cap) return { ...out, capped: true };
      seen++;
      if (f.type !== 'dir') {
        out.files++;
        out.bytes += f.size || 0;
      }
    }
    if (items.length < limit) return out;
  }
}
