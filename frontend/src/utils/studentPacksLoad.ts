import { fetchJobDetails, fetchJobOutputFileText, fetchJobStatus, fetchPhase2RerunStatus } from '../services/tapis';
import { NO_PACKS, parseStudentPacks, type StudentPack } from './studentPacks';

/** Never throws: a missing index (older run) gives no packs and a plain-words `error`. */
export async function loadStudentPacks(token: string, jobUuid: string): Promise<{ packs: StudentPack[]; error?: string }> {
  try {
    const job = await fetchJobDetails(token, jobUuid);
    const { runDir } = await fetchPhase2RerunStatus(token, job, (await fetchJobStatus(token, jobUuid)).status);
    if (!runDir) return { packs: [], error: NO_PACKS };
    const packs = parseStudentPacks(JSON.parse(await fetchJobOutputFileText(token, jobUuid, `${runDir}/exercises/student_packs.json`)));
    return packs.length ? { packs } : { packs, error: NO_PACKS };
  } catch {
    return { packs: [], error: NO_PACKS };
  }
}
