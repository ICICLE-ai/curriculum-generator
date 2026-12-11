import React, { useEffect, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { readSystemFile } from '../../services/tapis';
import { ErrorNote } from './helpers';

const TEXT = ['txt', 'log', 'py', 'ts', 'sh', 'yaml', 'yml', 'json', 'csv', 'md'];
const IMAGE = ['png', 'jpg', 'jpeg', 'gif', 'svg'];
const IMAGE_MAX = 10_000_000;
const CSV_ROWS = 50;

type Loaded =
  | { kind: 'text'; ext: string; text: string; truncated: boolean }
  | { kind: 'image'; url: string }
  | { kind: 'toolarge' };

// shortcut: no quoted-comma handling, fine for a glance at the first rows; use a CSV parser if previews look wrong.
const parseCsv = (text: string) => text.split(/\r?\n/).filter(Boolean).slice(0, CSV_ROWS + 1).map((l) => l.split(','));

export const FilePreview: React.FC<{ token: string; systemId: string; path: string; name: string }> = ({ token, systemId, path, name }) => {
  const ext = name.split('.').pop()?.toLowerCase() ?? '';
  const supported = TEXT.includes(ext) || IMAGE.includes(ext);
  const [data, setData] = useState<Loaded | null>(null);
  const [error, setError] = useState<unknown>(null);

  useEffect(() => {
    if (!supported) return;
    let cancelled = false;
    let url: string | null = null;
    setData(null);
    setError(null);
    (async () => {
      try {
        if (IMAGE.includes(ext)) {
          const { blob, truncated } = await readSystemFile(token, systemId, path, IMAGE_MAX);
          if (cancelled) return;
          if (truncated) return setData({ kind: 'toolarge' });
          url = URL.createObjectURL(ext === 'svg' ? new Blob([blob], { type: 'image/svg+xml' }) : blob);
          setData({ kind: 'image', url });
        } else {
          const { blob, truncated } = await readSystemFile(token, systemId, path, 1_000_000);
          const text = await blob.text();
          if (!cancelled) setData({ kind: 'text', ext, text, truncated });
        }
      } catch (e) {
        if (!cancelled) setError(e);
      }
    })();
    return () => {
      cancelled = true;
      if (url) URL.revokeObjectURL(url);
    };
  }, [token, systemId, path, ext, supported]);

  if (!supported) return <p className="muted mb-0">This kind of file can not be shown here. Download it to open it.</p>;
  if (error) return <ErrorNote err={error} />;
  if (!data) return <p className="muted mb-0">Loading...</p>;
  if (data.kind === 'toolarge') return <p className="muted mb-0">This file is too large to show; download it instead.</p>;
  if (data.kind === 'image') return <img src={data.url} alt={name} style={{ maxWidth: '100%' }} />;

  let body: React.ReactNode;
  if (data.ext === 'md') {
    body = <div><ReactMarkdown remarkPlugins={[remarkGfm]}>{data.text}</ReactMarkdown></div>;
  } else if (data.ext === 'csv') {
    const [head, ...rows] = parseCsv(data.text);
    body = head ? (
      <div className="table-wrap">
        <table className="data-table">
          <thead><tr>{head.map((c, i) => <th key={i} scope="col">{c}</th>)}</tr></thead>
          <tbody>{rows.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j}>{c}</td>)}</tr>)}</tbody>
        </table>
      </div>
    ) : <p className="muted mb-0">This file is empty.</p>;
  } else {
    let text = data.text;
    if (data.ext === 'json' && !data.truncated) {
      try { text = JSON.stringify(JSON.parse(text), null, 2); } catch { /* show as is */ }
    }
    body = <pre className="code-box mb-0" style={{ maxHeight: 480, overflow: 'auto' }}>{text}</pre>;
  }
  return (
    <div className="stack-sm">
      {data.truncated && <div className="alert alert-warning">Only the start of this file is shown; download it to see all of it.</div>}
      {body}
    </div>
  );
};
