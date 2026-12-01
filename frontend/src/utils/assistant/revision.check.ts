// Self-check for the revision plan builder: node --experimental-strip-types src/utils/assistant/revision.check.ts
import assert from 'node:assert/strict';
import { buildRevisionPlan, reviewJob, rippleWarning, type Finding } from './revision.ts';

const f = (id: string, week: number, module_id: string, target: Finding['target'], fix = `fix ${id}`): Finding => ({ id, week, module_id, plain_text: 'x', suggested_fix: fix, target, source: 's' });
const findings = [f('w02-f1', 2, 'a', 'slides'), f('w02-f2', 2, 'a', 'starter'), f('w02-f3', 2, 'a', 'not_editable'), f('w03-f1', 3, 'b', 'overview')];

const plan = buildRevisionPlan(
  findings,
  { 'w02-f1': { state: 'accepted' }, 'w02-f2': { state: 'edited', text: '  my version  ' }, 'w02-f3': { state: 'accepted' }, 'w03-f1': { state: 'dismissed' } },
  { a: 'Our class has no projector' }
);
assert.deepEqual(plan, { weeks: [{ week: 2, module_id: 'a', targets: ['slides', 'starter'], requests: ['fix w02-f1', 'my version', 'Our class has no projector'] }] });

// A note alone needs the targets the teacher ticked; without them the week is left out
assert.equal(buildRevisionPlan(findings, {}, { b: 'shorter please' }), null);
assert.deepEqual(buildRevisionPlan(findings, {}, { b: 'shorter please' }, { b: ['overview'] }), { weeks: [{ week: 3, module_id: 'b', targets: ['overview'], requests: ['shorter please'] }] });

// Limits
const many = Array.from({ length: 12 }, (_, i) => f(`x${i}`, 1, 'c', 'slides', 'y'.repeat(2000)));
const p = buildRevisionPlan(many, Object.fromEntries(many.map((m) => [m.id, { state: 'accepted' as const }])))!;
assert.equal(p.weeks[0].requests.length, 10);
assert.equal(p.weeks[0].requests[0].length, 1000);
assert.equal(buildRevisionPlan(findings, { 'w02-f3': { state: 'accepted' } }), null);

assert.equal(rippleWarning(2, []), null);
assert.equal(
  rippleWarning(2, [3, 4]),
  "Weeks 3-4 were written assuming students saw this week's original lesson. They won't be changed. Check they still make sense after this edit."
);
// the lesson review lives in the Phase 2 job's newest eval child, else in the job itself
{
  const jobs = [
    { uuid: 'e2', status: 'RUNNING', notes: { parent_job: 'p2', task: 'evaluate' } },
    { uuid: 'e1', status: 'FINISHED', notes: { parent_job: 'p2', task: 'evaluate' } },
    { uuid: 'r1', status: 'FINISHED', notes: { parent_job: 'p2', rerun: 'phase3' } },
  ];
  assert.deepEqual(reviewJob('p2', { auto_phase2: true }, jobs), { uuid: 'e2', status: 'RUNNING' });
  assert.deepEqual(reviewJob('e1', { task: 'evaluate', parent_job: 'p2' }, jobs), { uuid: 'e1' });
  assert.deepEqual(reviewJob('old', {}, jobs), { uuid: 'old' });
}
console.log('revision.check OK');
