import React from 'react';
import { JobArtifactsCard } from '../monitor';
import { downloadJobArtifact } from '../../services/tapis';
import { useJob } from './session';

export const ArtifactsCard: React.FC<{ jobUuid: string; onOpenFiles?: (jobUuid: string) => void }> = ({ jobUuid, onOpenFiles }) => {
  const { token, job, status } = useJob(jobUuid);
  return (
    <>
    <JobArtifactsCard
      macroStatus={status}
      job={job}
      token={token}
      onDownloadArtifact={(name) =>
        downloadJobArtifact(token!, jobUuid, name, job).catch((e) => alert(`Could not download ${name}: ${e instanceof Error ? e.message : 'File not available'}`))
      }
    />
    {onOpenFiles && <button type="button" className="btn btn-sm btn-secondary" onClick={() => onOpenFiles(jobUuid)}>See all files</button>}
    </>
  );
};
