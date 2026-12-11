// Parses exercises/student_packs.json (contract: dev/plans/student_pack_plan.md). Pure: no service imports.
export interface PackFile { path: string; bytes: number }
export interface StudentPack { week: number; moduleId: string; title: string; student: PackFile; teacher: PackFile; verified: 'exact' | 'widened' | 'full' }

export const NO_PACKS = 'No student packs for this run. Runs from before student packs were added can get them from a backfill job.';

const file = (v: any): PackFile | null =>
  v && typeof v.path === 'string' && v.path && typeof v.bytes === 'number' && v.bytes >= 0 ? { path: v.path, bytes: v.bytes } : null;

/** Valid entries only, sorted by week then title; anything that is not a list gives []. */
export function parseStudentPacks(data: unknown): StudentPack[] {
  if (!Array.isArray(data)) return [];
  const out: StudentPack[] = [];
  for (const e of data as any[]) {
    const student = file(e?.student);
    const teacher = file(e?.teacher);
    if (!student || !teacher || !Number.isFinite(e.week) || typeof e.module_id !== 'string' || typeof e.title !== 'string') continue;
    const verified = ['exact', 'widened', 'full'].includes(e.verified) ? e.verified : 'full';
    out.push({ week: e.week, moduleId: e.module_id, title: e.title, student, teacher, verified });
  }
  return out.sort((a, b) => a.week - b.week || a.title.localeCompare(b.title));
}
