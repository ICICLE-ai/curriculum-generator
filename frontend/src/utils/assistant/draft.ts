// Draft state helpers for the Curriculum Assistant. Everything the LLM sends goes through applyPatch/setWeekPlan/setWeek/editWeek.
import { DEFAULT_LLM_MODELS, generateCurriculumYaml } from '../yamlGenerator.ts';
import schema from '../../data/rootConfigSchema.json' with { type: 'json' };
import type { CurriculumModule, Draft, FieldChange, MissingField, PatchResult, ReuseSource } from './types.ts';

// Pydantic only emits min/max when declared on the Field; config.py enforces 4..24 in a validator, hence the fallbacks
const weeksSchema = schema.$defs.CurriculumConfig.properties.weeks.anyOf[0] as { minimum?: number; maximum?: number };
export const WEEKS_MIN = weeksSchema.minimum ?? 4;
export const WEEKS_MAX = weeksSchema.maximum ?? 24;
export const MODULES_PER_WEEK_MAX = 6;

/** A week can hold several modules, so the course length is the number of distinct weeks. */
export const weekCount = (modules: CurriculumModule[]) => new Set(modules.map((m) => m.week)).size;

export const DEFAULT_DRAFT: Draft = {
  domain: '',
  contextStatement: '',
  useCase: 'educational_curriculum',
  datasetPath: '',
  outputPath: '',
  classificationActive: true,
  classificationTask: '',
  segmentationActive: true,
  segmentationPrompt: '',
  xaiActive: true,
  device: 'cuda',
  batchSize: 16,
  imageSize: 518,
  maxSamples: null,
  seed: 42,
  llmModels: DEFAULT_LLM_MODELS,
  subject: '',
  targetLevel: '',
  modules: [],
  resources: [],
  jobName: '', // empty until the assistant names the run; runName() names it from the course otherwise
  codingExperience: '',
};

const dashSlug = (s: string) => s.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '');

/** The Tapis job name: the run name the assistant set, else the course's topic, level and date (e.g.
 * plant-diseases-grade-10-1129), so the jobs list doesn't read curriculum-run-4821. Capped at 48 characters so
 * follow-up suffixes (-rev, -p2) stay inside Tapis's 64. */
export function runName(d: Draft, now = new Date()): string {
  const set = dashSlug(d.jobName || '');
  if (set) return set.slice(0, 48).replace(/-+$/, '');
  const topic = dashSlug(d.topicName || d.subject || d.domain || '').slice(0, 30).replace(/-+$/, '') || 'course';
  const level = dashSlug(d.targetLevel || '').slice(0, 10).replace(/-+$/, '');
  const date = `${String(now.getMonth() + 1).padStart(2, '0')}${String(now.getDate()).padStart(2, '0')}`;
  return [topic, level, date].filter(Boolean).join('-');
}

const DIFFICULTIES = ['Beginner', 'Intermediate', 'Advanced'];
const TEXT_MAX = { domain: 200, contextStatement: 2000, subject: 200, targetLevel: 100, classificationTask: 500, segmentationPrompt: 500, outputPath: 300, topicName: 200, topicDescription: 1000, jobName: 100 } as const;
const BOOLS = ['classificationActive', 'segmentationActive', 'xaiActive'] as const;
const PATCH_KEYS = new Set<string>([...Object.keys(TEXT_MAX), ...BOOLS, 'weeks', 'codingExperience']);
const CODING = ['none', 'some', 'comfortable'] as const;

const isObj = (v: unknown): v is Record<string, unknown> => typeof v === 'object' && v !== null && !Array.isArray(v);
const rec = (v: object) => v as Record<string, unknown>;
const placeholder = (week: number): CurriculumModule => ({ id: `week_${week}`, title: '', week, context: '', difficulty: 'Beginner', learning_outcomes: [] });
const slug = (s: string) => s.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_|_$/g, '') || 'module';

function text(v: unknown, label: string, max: number, errs: string[]): string | undefined {
  if (typeof v !== 'string') return void errs.push(`${label} must be a string`);
  const t = v.trim();
  if (!t) return void errs.push(`${label} must not be empty`);
  if (t.length > max) return void errs.push(`${label} must be at most ${max} characters`);
  return t;
}

function relativePath(v: unknown, errs: string[]): string | undefined {
  const p = text(v, 'outputPath', TEXT_MAX.outputPath, errs);
  if (p !== undefined && (/^([a-zA-Z]:|[\\/])/.test(p) || p.split(/[\\/]/).includes('..'))) return void errs.push('outputPath must be a relative path without ..');
  return p === undefined ? p : underOutputs(p);
}

/** Results go in outputs/<name>: the Phase 2 rerun check (fetchPhase2RerunStatus) only looks inside outputs/ (run 6338 wrote to ./leaf_disease_course_output). */
export const underOutputs = (p: string): string => {
  const rel = p.trim().replace(/\\/g, '/').replace(/^(\.\/)+/, '').replace(/\/+$/, '');
  return rel.startsWith('outputs/') ? rel : `outputs/${rel}`;
};

// Validates the module fields present in `raw` (all required unless `partial`); returns the cleaned fields
function moduleFields(raw: Record<string, unknown>, label: string, partial: boolean, errs: string[]) {
  const allowed = ['title', 'context', 'difficulty', 'learning_outcomes', 'estimated_days'];
  for (const k of Object.keys(raw)) if (!allowed.includes(k)) errs.push(`${label}: unknown field "${k}"`);
  const out: Partial<CurriculumModule> = {};
  for (const k of ['title', 'context'] as const) {
    if (k in raw) out[k] = text(raw[k], `${label}.${k}`, k === 'title' ? 150 : 1500, errs);
    else if (!partial) errs.push(`${label}.${k} is required`);
  }
  if ('difficulty' in raw) {
    if (DIFFICULTIES.includes(raw.difficulty as string)) out.difficulty = raw.difficulty as CurriculumModule['difficulty'];
    else errs.push(`${label}.difficulty must be one of ${DIFFICULTIES.join(', ')}`);
  } else if (!partial) errs.push(`${label}.difficulty is required`);
  if ('learning_outcomes' in raw) {
    const lo = raw.learning_outcomes;
    if (!Array.isArray(lo) || lo.length < 1 || lo.length > 10) errs.push(`${label}.learning_outcomes must be an array of 1-10 strings`);
    else {
      const items = lo.map((o, i) => text(o, `${label}.learning_outcomes[${i}]`, 300, errs));
      if (!items.includes(undefined)) out.learning_outcomes = items as string[];
    }
  } else if (!partial) errs.push(`${label}.learning_outcomes is required`);
  if ('estimated_days' in raw) {
    const n = raw.estimated_days;
    if (Number.isInteger(n) && (n as number) >= 1 && (n as number) <= 14) out.estimated_days = n as number;
    else errs.push(`${label}.estimated_days must be an integer 1-14`);
  }
  return out;
}

const diff = (field: string, from: unknown, to: unknown): FieldChange[] => (JSON.stringify(from) === JSON.stringify(to) ? [] : [{ field, from, to }]);
const fail = (d: Draft, errors: string[]): PatchResult => ({ ok: false, draft: d, errors, changes: [] });

export function applyPatch(d: Draft, patch: unknown): PatchResult {
  if (!isObj(patch)) return fail(d, ['patch must be an object']);
  const errs: string[] = [];
  const next: Draft = { ...d };
  for (const [k, v] of Object.entries(patch)) {
    if (k === 'datasetPath') errs.push("datasetPath can only be set by the educator's upload or picker");
    else if (d.reuseFrom && (PHASE1_KEYS as readonly string[]).includes(k)) errs.push(`${k} comes from the reused run ${d.reuseFrom.name} and can't change; to analyse the images differently, the educator stops reusing it on the reuse card`);
    else if (!PATCH_KEYS.has(k)) errs.push(`unknown field "${k}"`);
    else if (k === 'weeks') {
      if (!Number.isInteger(v) || (v as number) < WEEKS_MIN || (v as number) > WEEKS_MAX) errs.push(`weeks must be an integer between ${WEEKS_MIN} and ${WEEKS_MAX}`);
      else {
        const n = v as number;
        const added = Array.from({ length: n }, (_, i) => i + 1).filter((w) => !d.modules.some((m) => m.week === w)).map(placeholder);
        next.modules = [...d.modules.filter((m) => m.week <= n), ...added].sort((a, b) => a.week - b.week);
      }
    } else if (k === 'codingExperience') {
      if ((CODING as readonly unknown[]).includes(v)) next.codingExperience = v as Draft['codingExperience'];
      else errs.push(`codingExperience must be one of ${CODING.join(', ')}`);
    } else if ((BOOLS as readonly string[]).includes(k)) {
      if (typeof v === 'boolean') rec(next)[k] = v;
      else errs.push(`${k} must be a boolean`);
    } else {
      const t = k === 'outputPath' ? relativePath(v, errs) : text(v, k, TEXT_MAX[k as keyof typeof TEXT_MAX], errs);
      if (t !== undefined) rec(next)[k] = t;
    }
  }
  if (errs.length) return fail(d, errs);
  const changes = Object.keys(patch).flatMap((k) => (k === 'weeks' ? diff('weeks', weekCount(d.modules), weekCount(next.modules)) : diff(k, rec(d)[k], rec(next)[k])));
  return { ok: true, draft: next, errors: [], changes };
}

// One new module: validated fields, the given week, and an id unique among `used`
function newModule(raw: Record<string, unknown>, week: number, label: string, used: Set<string>, errs: string[]): CurriculumModule {
  const f = moduleFields(raw, label, false, errs);
  const base = slug(f.title ?? '');
  let id = base;
  for (let n = 2; used.has(id); n++) id = `${base}_${n}`;
  used.add(id);
  return { ...placeholder(week), ...f, id, week };
}

function weekErrors(modules: CurriculumModule[]): string[] {
  const counts = new Map<number, number>();
  for (const m of modules) counts.set(m.week, (counts.get(m.week) ?? 0) + 1);
  const n = counts.size;
  const errs: string[] = [];
  if (n < WEEKS_MIN || n > WEEKS_MAX) errs.push(`the plan needs ${WEEKS_MIN} to ${WEEKS_MAX} weeks, got ${n}`);
  const gap = Array.from({ length: n }, (_, i) => i + 1).find((w) => !counts.has(w));
  if (gap) errs.push(`weeks must be numbered 1 to ${n} with no gaps; week ${gap} is missing`);
  for (const [w, c] of counts) if (c > MODULES_PER_WEEK_MAX) errs.push(`week ${w} has ${c} modules; at most ${MODULES_PER_WEEK_MAX}`);
  return errs;
}

/** The whole plan. Each module may carry a week number (several modules can share a week); with none, module n is week n. */
export function setWeekPlan(d: Draft, modules: unknown): PatchResult {
  if (!Array.isArray(modules)) return fail(d, ['modules must be an array']);
  const given = modules.filter((m) => isObj(m) && 'week' in m).length;
  if (given && given !== modules.length) return fail(d, ['give every module a week number, or none (then module n is week n)']);
  const errs: string[] = [];
  const used = new Set<string>();
  const next = modules.map((m, i): CurriculumModule => {
    const label = given ? `module ${i + 1}` : `week ${i + 1}`;
    if (!isObj(m)) {
      errs.push(`${label} must be an object`);
      return placeholder(i + 1);
    }
    const { week, ...fields } = m;
    const w = given ? week : i + 1;
    if (!Number.isInteger(w) || (w as number) < 1 || (w as number) > WEEKS_MAX) errs.push(`${label}.week must be an integer 1-${WEEKS_MAX}`);
    return newModule(fields, w as number, label, used, errs);
  });
  if (!errs.length) errs.push(...weekErrors(next));
  if (errs.length) return fail(d, errs);
  next.sort((a, b) => a.week - b.week); // stable: modules of one week keep the order given
  return { ok: true, draft: { ...d, modules: next }, errors: [], changes: diff('modules', d.modules, next) };
}

/** Replace the modules of one existing week, e.g. split it into several shorter ones. */
export function setWeek(d: Draft, week: number, modules: unknown): PatchResult {
  if (!d.modules.some((m) => m.week === week)) return fail(d, [`there is no week ${week} in the plan; use set_week_plan to change the number of weeks`]);
  if (!Array.isArray(modules) || modules.length < 1 || modules.length > MODULES_PER_WEEK_MAX) return fail(d, [`modules must be an array of 1-${MODULES_PER_WEEK_MAX} modules`]);
  const errs: string[] = [];
  const used = new Set(d.modules.filter((m) => m.week !== week).map((m) => m.id));
  const mine = modules.map((m, i) => {
    const label = `week ${week} module ${i + 1}`;
    if (isObj(m)) return newModule(m, week, label, used, errs);
    errs.push(`${label} must be an object`);
    return placeholder(week);
  });
  if (errs.length) return fail(d, errs);
  const next = [...d.modules.filter((m) => m.week < week), ...mine, ...d.modules.filter((m) => m.week > week)];
  const titles = (ms: CurriculumModule[]) => ms.filter((m) => m.week === week).map((m) => m.title);
  return { ok: true, draft: { ...d, modules: next }, errors: [], changes: diff(`week ${week}`, titles(d.modules), titles(next)) };
}

/** Edit one module. `module` (1 = first) picks it when the week has several. */
export function editWeek(d: Draft, week: number, patch: unknown, module?: number): PatchResult {
  const mine = d.modules.flatMap((m, i) => (m.week === week ? [i] : []));
  if (!mine.length) return fail(d, [`there is no week ${week} in the plan`]);
  if (module === undefined && mine.length > 1) return fail(d, [`week ${week} has ${mine.length} modules; say which with module (1-${mine.length})`]);
  const n = module ?? 1;
  if (!Number.isInteger(n) || n < 1 || n > mine.length) return fail(d, [`module must be 1-${mine.length} for week ${week}`]);
  if (!isObj(patch)) return fail(d, ['patch must be an object']);
  const idx = mine[n - 1];
  const label = mine.length > 1 ? `week ${week} module ${n}` : `week ${week}`;
  const errs: string[] = [];
  const f = moduleFields(patch, label, true, errs);
  if (errs.length) return fail(d, errs);
  const next = { ...d.modules[idx], ...f };
  const modules = d.modules.map((m, i) => (i === idx ? next : m));
  const changes = Object.keys(f).flatMap((k) => diff(`${label}.${k}`, rec(d.modules[idx])[k], rec(next)[k]));
  return { ok: true, draft: { ...d, modules }, errors: [], changes };
}

/** Draft fields Phase 1 used; a course that reuses a run's Phase 1 results keeps that run's values. */
export const PHASE1_KEYS = ['datasetPath', 'classificationActive', 'classificationTask', 'segmentationActive', 'segmentationPrompt', 'xaiActive'] as const;
type Phase1Settings = Partial<Pick<Draft, (typeof PHASE1_KEYS)[number] | 'domain'>>;

/** The Phase 1 settings of a run's YAML, as written by yamlGenerator (and hand-edited files in the same shape). */
export function phase1Settings(yaml: string): Phase1Settings {
  const value = (src: string, key: string) => {
    const m = new RegExp(String.raw`^\s*${key}:[ \t]*(?:"([^"]*)"|'([^']*)'|([^#\n]*?))[ \t]*(?:#.*)?$`, 'm').exec(src);
    return m ? (m[1] ?? m[2] ?? m[3] ?? '').trim() : undefined;
  };
  // Each pipeline stage is a "- name: X" block; the block runs to the next one
  const stage = (name: string) =>
    yaml.split(/^\s*-\s+name:/m).slice(1).find((block) => new RegExp(String.raw`^\s*["']?${name}["']?\s*$`).test(block.split('\n')[0]));
  const active = (block?: string) => Boolean(block && value(block, 'active') !== 'false');
  const cls = stage('Classification');
  const seg = stage('Segmentation');
  const out: Phase1Settings = {
    classificationActive: active(cls),
    classificationTask: (cls && value(cls, 'task_type')) || '',
    segmentationActive: active(seg),
    segmentationPrompt: (seg && value(seg, 'prompt')) || '',
    xaiActive: active(stage('VisualXAI')),
  };
  const root = value(yaml, 'root_path');
  if (root) out.datasetPath = root;
  const domain = value(yaml, 'domain');
  if (domain) out.domain = domain;
  return out;
}

/** Reuse `source`'s Phase 1 results: its settings replace the draft's, and they stay locked while it is reused. */
export function setReuse(d: Draft, source: ReuseSource, settings: Phase1Settings): Draft {
  const known = Object.fromEntries(Object.entries(settings).filter(([, v]) => v !== undefined));
  return { ...d, ...known, domain: d.domain || settings.domain || '', reuseFrom: source };
}

export function clearReuse(d: Draft): Draft {
  const { reuseFrom: _r, ...rest } = d;
  return rest;
}

export function setDataset(d: Draft, path: string): Draft {
  return { ...d, datasetPath: path };
}

export function missingFields(d: Draft): MissingField[] {
  const out: MissingField[] = [];
  const need = (ok: unknown, field: string, question: string) => {
    if (!ok) out.push({ field, question });
  };
  need(d.domain.trim(), 'domain', 'What field or domain is the course for (for example, plant biology)?');
  need(d.contextStatement.trim(), 'contextStatement', 'Briefly, what is the course about and what should students get out of it?');
  need(d.targetLevel.trim(), 'targetLevel', 'Which students is it for (grade or level)?');
  // `?? ''`: drafts saved before this field existed
  need(d.codingExperience ?? '', 'codingExperience', 'How much coding have the students done: none, some, or comfortable with Python? If the teacher is unsure, use none.');
  need(d.modules.length, 'weeks', `How many weeks should the course run (${WEEKS_MIN} to ${WEEKS_MAX})?`);
  // Before the dataset, so the model drafts the plan as soon as it knows topic, level and length.
  // An unwritten plan is one item, not 3 per week, so it doesn't drown the rest of the list.
  if (d.modules.length && d.modules.every((m) => !m.title.trim())) {
    out.push({ field: 'modules', question: 'Propose the whole weekly plan now with set_week_plan, then ask the educator to review it.' });
  } else {
    const weeks = [...new Set(d.modules.map((m) => m.week))].sort((a, b) => a - b);
    if (weeks.some((w, i) => w !== i + 1)) out.push({ field: 'modules', question: `The weeks must be numbered 1 to ${weeks.length} with no gaps; fix the plan.` });
    const seen = new Map<number, number>();
    for (const m of d.modules) {
      const n = (seen.get(m.week) ?? 0) + 1;
      seen.set(m.week, n);
      const label = d.modules.filter((x) => x.week === m.week).length > 1 ? `week ${m.week} module ${n}` : `week ${m.week}`;
      const Label = label[0].toUpperCase() + label.slice(1);
      need(m.title.trim(), `${label}.title`, `${Label} needs a title.`);
      need(m.context.trim(), `${label}.context`, `${Label} needs a short description of what it covers.`);
      need(m.learning_outcomes.length, `${label}.learning_outcomes`, `${Label} needs at least one learning outcome.`);
    }
  }
  // A reused run's images were analysed already; its dataset path is only carried along in the YAML
  if (!d.reuseFrom) need(d.datasetPath.trim(), 'datasetPath', 'Which image dataset should the course use? Ask them to upload one or pick an existing one.');
  need(d.subject.trim(), 'subject', 'Propose a short subject name for the course and confirm it.');
  if (d.classificationActive) need(d.classificationTask.trim(), 'classificationTask', 'Propose what the image classification task should be and confirm it.');
  if (d.segmentationActive) need(d.segmentationPrompt.trim(), 'segmentationPrompt', 'Propose what the segmentation step should outline in the images and confirm it.');
  need(d.outputPath.trim(), 'outputPath', 'Propose a short results folder name (it goes under outputs/) and confirm it.');
  return out;
}

export function validateDraft(d: Draft): string[] {
  const errs = missingFields(d).map((m) => `${m.field}: ${m.question}`);
  const n = weekCount(d.modules);
  if (n && (n < WEEKS_MIN || n > WEEKS_MAX)) errs.push(`weeks must be between ${WEEKS_MIN} and ${WEEKS_MAX}`);
  if (d.outputPath) relativePath(d.outputPath, errs);
  return errs;
}

/** The draft and what is missing, put into the system prompt every model call so the model never spends a call reading state. */
export function draftContext(d: Draft): string {
  const { llmModels: _m, device: _d, batchSize: _b, imageSize: _i, maxSamples: _s, seed: _e, resources: _r, ...shown } = d;
  return JSON.stringify({ draft: { ...shown, weeks: weekCount(d.modules) }, missing: missingFields(d) });
}

const CODING_PHRASE: Record<string, string> = {
  none: 'no prior coding experience',
  some: 'some coding experience',
  comfortable: 'comfortable with Python',
};

/** target_level as the pipeline sees it: every Phase 2 prompt reads it (CurriculumConfig.level), so the coding level goes in here. */
export const pipelineLevel = (d: Draft): string =>
  d.codingExperience ? `${d.targetLevel.trim()} (${CODING_PHRASE[d.codingExperience]})` : d.targetLevel.trim();

/** The YAML the run uses; the review card's preview and the submit both go through this. */
// underOutputs here too: drafts saved before the outputs/ rule
export const draftYaml = (d: Draft): string =>
  generateCurriculumYaml({ ...d, targetLevel: pipelineLevel(d), outputPath: d.outputPath && underOutputs(d.outputPath) });
