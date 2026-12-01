// Self-check for the assistant draft helpers: node --experimental-strip-types src/utils/assistant/draft.check.ts
import assert from 'node:assert/strict';
import { DEFAULT_DRAFT, WEEKS_MAX, WEEKS_MIN, applyPatch, clearReuse, draftYaml, phase1Settings, pipelineLevel, editWeek, missingFields, runName, setDataset, setReuse, setWeek, setWeekPlan, validateDraft, weekCount } from './draft.ts';

const fields = (d: Parameters<typeof missingFields>[0]) => missingFields(d).map((m) => m.field);

// untrusted input is rejected and the draft is returned unchanged
let r = applyPatch(DEFAULT_DRAFT, { datasetPath: '/data/x' });
assert.ok(!r.ok && r.draft === DEFAULT_DRAFT && r.errors[0].includes('datasetPath can only be set'));
r = applyPatch(DEFAULT_DRAFT, { domain: 'Biology', bogus: 1 });
assert.ok(!r.ok && r.errors.some((e) => e.includes('bogus')));
assert.ok(!applyPatch(DEFAULT_DRAFT, { weeks: WEEKS_MAX + 1 }).ok);
assert.ok(!applyPatch(DEFAULT_DRAFT, { weeks: WEEKS_MIN - 1 }).ok);
assert.ok(!applyPatch(DEFAULT_DRAFT, { weeks: 6.5 }).ok);
assert.ok(!applyPatch(DEFAULT_DRAFT, { outputPath: '../out' }).ok);
assert.ok(!applyPatch(DEFAULT_DRAFT, { domain: '   ' }).ok);
assert.ok(!applyPatch(DEFAULT_DRAFT, 'domain').ok);

// weeks resizes modules; changes list only what changed
r = applyPatch(DEFAULT_DRAFT, { weeks: 6, domain: '  Biology ' });
assert.ok(r.ok && r.draft.modules.length === 6 && r.draft.modules[5].week === 6 && r.draft.domain === 'Biology');
assert.deepEqual(r.changes.map((c) => c.field), ['weeks', 'domain']);
assert.equal(applyPatch(r.draft, { weeks: 4 }).draft.modules.length, 4);
assert.deepEqual(applyPatch(r.draft, { domain: 'Biology' }).changes, []);

// missingFields order
assert.deepEqual(fields(DEFAULT_DRAFT), ['domain', 'contextStatement', 'targetLevel', 'codingExperience', 'weeks', 'datasetPath', 'subject', 'classificationTask', 'segmentationPrompt', 'outputPath']);

// weeks set but plan unwritten: one 'modules' item, right after weeks and before the dataset
const sized = applyPatch(DEFAULT_DRAFT, { weeks: 6 }).draft;
assert.deepEqual(fields(sized), ['domain', 'contextStatement', 'targetLevel', 'codingExperience', 'modules', 'datasetPath', 'subject', 'classificationTask', 'segmentationPrompt', 'outputPath']);
// a partly written plan reports the blank weeks individually
const partial = editWeek(sized, 1, { title: 'Intro', context: 'c', learning_outcomes: ['o'] }).draft;
assert.deepEqual(fields(partial).slice(4, 7), ['week 2.title', 'week 2.context', 'week 2.learning_outcomes']);

// a week plan: unique ids, week numbers from index
const mod = (title: string) => ({ title, context: 'c', difficulty: 'Beginner', learning_outcomes: ['o'] });
const plan = setWeekPlan(DEFAULT_DRAFT, [mod('Intro'), mod('Intro'), mod('Data & Models'), mod('Intro')]);
assert.ok(plan.ok);
assert.deepEqual(plan.draft.modules.map((m) => m.id), ['intro', 'intro_2', 'data_models', 'intro_3']);
assert.deepEqual(plan.draft.modules.map((m) => m.week), [1, 2, 3, 4]);
assert.ok(!setWeekPlan(DEFAULT_DRAFT, [mod('a')]).ok);
assert.ok(!setWeekPlan(DEFAULT_DRAFT, plan.draft.modules.map(() => ({ ...mod('x'), difficulty: 'Hard' }))).ok);

// a fully filled draft has nothing missing and validates
let d = applyPatch(plan.draft, {
  domain: 'Biology', contextStatement: 'Leaf disease', targetLevel: 'Grade 9', codingExperience: 'none', subject: 'Plant health',
  classificationTask: 'healthy vs diseased', segmentationPrompt: 'leaf', outputPath: 'output/run1',
}).draft;
assert.deepEqual(fields(d), ['datasetPath']);
d = setDataset(d, '/data/leaves');
assert.deepEqual(missingFields(d), []);
assert.deepEqual(validateDraft(d), []);

// editWeek validates, changes only the given fields, and keeps the id
assert.ok(!editWeek(d, 2, { title: 'Models', learning_outcomes: [] }).ok);
const e = editWeek(d, 2, { title: 'Models' });
assert.ok(e.ok && e.draft.modules[1].title === 'Models' && e.draft.modules[1].id === 'intro_2' && e.changes.length === 1);
assert.ok(!editWeek(d, 9, { title: 'x' }).ok);
assert.deepEqual(fields({ ...d, modules: [...d.modules.slice(0, 3), { ...d.modules[3], week: 5 }] }), ['modules']);

// several modules in one week: week numbers given, order within a week kept, weeks counted not modules
const wk = (week: number, title: string) => ({ ...mod(title), week });
const multi = setWeekPlan(d, [wk(1, 'Cells'), wk(1, 'Variables'), wk(2, 'Loops'), wk(1, 'Lists'), wk(3, 'Data'), wk(4, 'Models')]);
assert.ok(multi.ok, multi.errors.join());
assert.deepEqual(multi.draft.modules.map((m) => `${m.week}:${m.title}`), ['1:Cells', '1:Variables', '1:Lists', '2:Loops', '3:Data', '4:Models']);
assert.equal(weekCount(multi.draft.modules), 4);
assert.deepEqual(validateDraft(multi.draft), []);
assert.ok(!setWeekPlan(d, [wk(1, 'a'), wk(2, 'b'), wk(3, 'c'), wk(5, 'e')]).ok, 'gap');
assert.ok(!setWeekPlan(d, [wk(1, 'a'), wk(1, 'b'), wk(1, 'c'), wk(1, 'd')]).ok, 'only 1 week');
assert.ok(!setWeekPlan(d, [wk(1, 'a'), mod('b'), mod('c'), mod('d')]).ok, 'week on some modules only');
assert.ok(!setWeekPlan(d, [...Array.from({ length: 7 }, (_, i) => wk(1, `m${i}`)), wk(2, 'b'), wk(3, 'c'), wk(4, 'd')]).ok, '7 in a week');

// set_week splits one week into several modules; the others stay; ids stay unique
const split = setWeek(d, 1, [{ ...mod('Data & Models'), estimated_days: 2 }, { ...mod('Loops'), estimated_days: 2 }, { ...mod('Lists'), estimated_days: 2 }]);
assert.ok(split.ok, split.errors.join());
assert.deepEqual(split.draft.modules.map((m) => `${m.week}:${m.id}`), ['1:data_models_2', '1:loops', '1:lists', '2:intro_2', '3:data_models', '4:intro_3']);
assert.equal(weekCount(split.draft.modules), 4);
assert.ok(!setWeek(d, 9, [mod('x')]).ok);
assert.ok(!setWeek(d, 1, []).ok);
// edit_week must say which module once a week has several
assert.ok(!editWeek(split.draft, 1, { title: 'X' }).ok);
const e2 = editWeek(split.draft, 1, { title: 'Looping' }, 2);
assert.ok(e2.ok && e2.draft.modules[1].title === 'Looping' && e2.draft.modules[0].title === 'Data & Models');
assert.ok(!editWeek(split.draft, 1, { title: 'X' }, 4).ok);
// a blank module in a shared week is named by its position
const blankSecond = { ...split.draft, modules: split.draft.modules.map((m, i) => (i === 1 ? { ...m, title: '' } : m)) };
assert.deepEqual(fields(blankSecond), ['week 1 module 2.title']);
// changing the number of weeks keeps a week's extra modules and drops later weeks
const shorter = applyPatch(split.draft, { weeks: 5 });
assert.ok(shorter.ok && weekCount(shorter.draft.modules) === 5 && shorter.draft.modules.length === 7);
console.log('draft.check ok');

// coding experience: enum only, and it reaches target_level in the YAML the run uses
assert.ok(!applyPatch(DEFAULT_DRAFT, { codingExperience: 'expert' }).ok);
assert.equal(pipelineLevel(d), 'Grade 9 (no prior coding experience)');
assert.match(draftYaml(d), /Grade 9 \(no prior coding experience\)/);
assert.equal(pipelineLevel({ ...d, codingExperience: '' }), 'Grade 9');
console.log('draft.check coding ok');

// results always land under outputs/ (the Phase 2 rerun check only looks there)
assert.equal(applyPatch(DEFAULT_DRAFT, { outputPath: 'leaf_disease_course_output' }).draft.outputPath, 'outputs/leaf_disease_course_output');
assert.equal(applyPatch(DEFAULT_DRAFT, { outputPath: './outputs/run1/' }).draft.outputPath, 'outputs/run1');
assert.ok(!applyPatch(DEFAULT_DRAFT, { outputPath: '../escape' }).ok);
assert.match(draftYaml({ ...d, outputPath: 'old_style_folder' }), /directory: "outputs\/old_style_folder"/);
// run names come from the course when the assistant set none, and are cleaned when it did
const nov29 = new Date(2026, 10, 29);
assert.equal(runName({ ...DEFAULT_DRAFT, subject: 'Plant Diseases!', targetLevel: 'Grade 10' }, nov29), 'plant-diseases-grade-10-1129');
assert.equal(runName(DEFAULT_DRAFT, nov29), 'course-1129');
assert.equal(runName({ ...DEFAULT_DRAFT, jobName: '  My Leaf Run ' }, nov29), 'my-leaf-run');
assert.ok(runName({ ...DEFAULT_DRAFT, jobName: 'x'.repeat(100) }).length <= 48);
console.log('draft.check outputs ok');

// reusing an earlier run: its Phase 1 settings come from its YAML, stay locked, and no dataset is asked for
{
  const src = { ...d, classificationTask: 'healthy vs diseased', segmentationActive: false, xaiActive: true, domain: 'Plant health' };
  const got = phase1Settings(draftYaml(src));
  assert.deepEqual(got, { classificationActive: true, classificationTask: 'healthy vs diseased', segmentationActive: false, segmentationPrompt: '', xaiActive: true, datasetPath: '/data/leaves', domain: 'Plant health' });
  const hand = phase1Settings(`dataset:\n  root_path: /scratch/x  # images\npipeline:\n  stages:\n    - name: Classification\n      active: false\n      task_type: 'a vs b'\n    - name: 'Segmentation'\n      prompt: leaf\n`);
  assert.equal(hand.datasetPath, '/scratch/x');
  assert.equal(hand.classificationActive, false);
  assert.equal(hand.segmentationActive, true);
  assert.equal(hand.segmentationPrompt, 'leaf');
  assert.equal(hand.xaiActive, false);
  const source = { jobUuid: 'u1', name: 'leaf-disease-course', path: '/scratch/jobs/u1' };
  const reused = setReuse({ ...d, datasetPath: '' }, source, { ...got, datasetPath: undefined });
  assert.ok(!fields(reused).includes('datasetPath'));
  assert.ok(!applyPatch(reused, { classificationTask: 'other' }).ok);
  assert.ok(!applyPatch(reused, { xaiActive: false }).ok);
  assert.ok(applyPatch(reused, { subject: 'Biology 2' }).ok);
  assert.equal(clearReuse(reused).reuseFrom, undefined);
  assert.ok(applyPatch(clearReuse(reused), { classificationTask: 'other' }).ok);
  console.log('draft.check reuse ok');
}
