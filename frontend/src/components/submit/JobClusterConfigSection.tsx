import React, { useState } from 'react';
import { FolderOpen } from 'lucide-react';
import type { TapisFileItem } from '../../services/tapis';
import { Dialog } from '../ui';
import { FileList } from '../files/FileList';

interface JobClusterConfigSectionProps {
  configFilePath: string;
  onChangeConfigFilePath: (val: string) => void;
  systemRootDir: string;
  cleanUsername: string;
  userConfigFiles: TapisFileItem[];
  isLoadingConfigs: boolean;
}

export const JobClusterConfigSection: React.FC<JobClusterConfigSectionProps> = ({
  configFilePath,
  onChangeConfigFilePath,
  systemRootDir,
  cleanUsername,
  userConfigFiles,
  isLoadingConfigs,
}) => {
  const [browsing, setBrowsing] = useState(false);
  const [query, setQuery] = useState('');
  const pathOf = (file: TapisFileItem) => file.clusterPath || `${systemRootDir}users/${cleanUsername}/${file.name}`;
  const shown = userConfigFiles
    .filter((f) => f.name.toLowerCase().includes(query.trim().toLowerCase()))
    .sort((a, b) => (b.lastModified ?? '').localeCompare(a.lastModified ?? ''));

  return (
    <div className="stack" data-tour="job-cluster">
      <div className="section-title">Config File</div>

      <div className="form-group">
        <label htmlFor="submit-config-path" className="form-label">
          Path on cluster
        </label>
        <div className="row">
          <input
            id="submit-config-path"
            type="text"
            className="mono"
            style={{ flex: 1 }}
            value={configFilePath}
            onChange={(e) => onChangeConfigFilePath(e.target.value)}
            placeholder={`${systemRootDir || '/cluster/path/'}users/${cleanUsername}/config.yaml`}
          />
          <button type="button" className="btn btn-secondary" onClick={() => setBrowsing(true)}>
            <FolderOpen size={15} aria-hidden="true" />
            <span>Browse{userConfigFiles.length ? ` (${userConfigFiles.length})` : ''}</span>
          </button>
        </div>
      </div>

      {browsing && (
        <Dialog title="Saved configs" onClose={() => setBrowsing(false)} width={720}>
          <div className="stack">
            <input
              type="search"
              aria-label="Filter configs"
              placeholder="Filter by name"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
            <FileList
              items={shown}
              isLoading={isLoadingConfigs}
              error={null}
              loadingText="Loading configs..."
              emptyText={query ? 'No configs match.' : 'No saved configs yet. Export one from Curriculum Config.'}
              onOpenFolder={() => {}}
              onOpenFile={(f) => {
                onChangeConfigFilePath(pathOf(f));
                setBrowsing(false);
              }}
              detailed
              actionsLabel=""
              renderActions={(f) => (configFilePath === pathOf(f) ? <span className="badge badge-success">Selected</span> : null)}
            />
          </div>
        </Dialog>
      )}
    </div>
  );
};
