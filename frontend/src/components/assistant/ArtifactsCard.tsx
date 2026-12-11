import React from 'react';
import { JobArtifactsCard } from '../monitor';
import { downloadJobArtifact } from '../../services/tapis';
import { useJob } from './session';
import { StudentPacksCard } from '../courses/StudentPacksCard';
import type { StudentPack } from '../../utils/studentPacks';

export const ArtifactsCard: React.FC<{ jobUuid: string; onOpenFiles?: (jobUuid: string) => void; onPacks?: (packs: StudentPack[]) => void }> = ({ jobUuid, onOpenFiles, onPacks }) => {
  const { token, job, status } = useJob(jobUuid);
  return (
    <>
    <StudentPacksCard jobUuid={jobUuid} job={job} token={token} onLoaded={onPacks} />
    <JobArtifactsCard
      macroStatus={status}
      job={job}
      token={token}
      onDownloadArtifact={(name, isDir, onProgress) =>
        downloadJobArtifact(token!, jobUuid, name, job, isDir, onProgress).catch((e) => alert(`Could not download ${name}: ${e instanceof Error ? e.message : 'File not available'}`))
      }
    />
    {onOpenFiles && <button type="button" className="btn btn-sm btn-secondary" onClick={() => onOpenFiles(jobUuid)}>See all files</button>}
    </>
  );
};
