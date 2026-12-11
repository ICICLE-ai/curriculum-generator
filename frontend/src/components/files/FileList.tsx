import React from 'react';
import { Folder, FileText, FileCode, Image } from 'lucide-react';
import type { TapisFileItem } from '../../services/tapis';
import { formatBytes } from '../../utils/format';

interface FileListProps {
  items: TapisFileItem[];
  isLoading: boolean;
  error: string | null;
  loadingText: string;
  emptyText?: string;
  onOpenFolder: (name: string) => void;
  /** When set, file names are buttons too (the Files page previews them). */
  onOpenFile?: (item: TapisFileItem) => void;
  /** Last column of each row (Select, Download/Delete...). */
  renderActions?: (item: TapisFileItem) => React.ReactNode;
  actionsLabel?: string;
  /** Real column headers, a Modified column and name cells as row headers (Files page). */
  detailed?: boolean;
}

const rowHeaderStyle: React.CSSProperties = {
  background: 'transparent', color: 'var(--text)', fontWeight: 'normal', fontSize: 'inherit', textTransform: 'none', letterSpacing: 'normal',
};

const icon = (name: string) => {
  const ext = name.split('.').pop()?.toLowerCase() ?? '';
  if (['png', 'jpg', 'jpeg', 'gif', 'svg'].includes(ext)) return <Image size={14} aria-hidden="true" />;
  if (['py', 'ts', 'sh', 'yaml', 'yml', 'json'].includes(ext)) return <FileCode size={14} aria-hidden="true" />;
  return <FileText size={14} aria-hidden="true" />;
};

/** Folder/file table shared by the dataset browser and the Files page. */
export const FileList: React.FC<FileListProps> = ({
  items, isLoading, error, loadingText, emptyText = 'Empty directory.', onOpenFolder, onOpenFile, renderActions, actionsLabel = 'Actions', detailed = false,
}) => {
  if (isLoading) return <p className="muted">{loadingText}</p>;
  if (error) return <div role="alert" className="alert alert-error">{error}</div>;
  if (items.length === 0) return <div className="empty-state">{emptyText}</div>;
  return (
    <div className={`table-wrap${detailed ? '' : ' table-scroll'}`}>
      <table className="data-table">
        {detailed && (
          <thead>
            <tr>
              <th scope="col">Name</th>
              <th scope="col" className="col-right">Size</th>
              <th scope="col">Modified</th>
              <th scope="col" className="col-right">{actionsLabel}</th>
            </tr>
          </thead>
        )}
        <tbody>
          {items.map((item) => {
            const isDir = item.type === 'dir';
            const name = isDir ? (
              <button type="button" className="dir-link" onClick={() => onOpenFolder(item.name)}>
                <Folder size={14} aria-hidden="true" />
                <span>{item.name}/</span>
              </button>
            ) : onOpenFile ? (
              <button type="button" className="dir-link" onClick={() => onOpenFile(item)}>
                {icon(item.name)}
                <span>{item.name}</span>
              </button>
            ) : (
              <span className="row mono muted">
                <FileText size={14} aria-hidden="true" />
                <span>{item.name}</span>
              </span>
            );
            return (
              <tr key={item.name}>
                {detailed ? <th scope="row" style={rowHeaderStyle}>{name}</th> : <td>{name}</td>}
                <td className="mono muted col-right" style={{ width: '90px' }}>{isDir ? (detailed ? '—' : 'dir') : formatBytes(item.size)}</td>
                {detailed && <td className="muted">{item.lastModified ? new Date(item.lastModified).toLocaleString() : '—'}</td>}
                <td className="col-right" style={detailed ? undefined : { width: '100px' }}>{renderActions?.(item)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
};
