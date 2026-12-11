// Self-check for the file guard: node --experimental-strip-types src/utils/fileGuard.check.ts
import assert from 'node:assert/strict';
import { canDelete, canDeleteRun, deleteWarning, normalizePath, rootOf, type FileRoot } from './fileGuard.ts';

const me: FileRoot = { kind: 'user', label: 'My files', path: 'users/jdoe' };
const done: FileRoot = { kind: 'job', label: 'done', path: 'jobs/a', jobUuid: 'a', jobStatus: 'FINISHED' };
const live: FileRoot = { kind: 'job', label: 'live', path: 'jobs/b', jobUuid: 'b', jobStatus: 'RUNNING' };
const roots = [me, done, live];
const ok = (p: string) => canDelete(p, roots).ok;

assert.equal(normalizePath('/a//b/./c/'), 'a/b/c');
for (const bad of ['', '/', 'a/../b', '..', 'a\\b','a\0b']) assert.equal(normalizePath(bad), null, bad);

assert.equal(rootOf('users/jdoe2/x', roots), null);
assert.equal(rootOf('users/jdoe', roots)?.kind, 'user');
assert.equal(rootOf('/users//jdoe/x/', roots)?.path, 'users/jdoe');

assert.ok(ok('users/jdoe/notes.txt'));
assert.ok(ok('/users/jdoe//a/'));
assert.ok(!ok('users/jdoe'));
assert.ok(!ok('users/jdoe/../other/x'));
assert.ok(!ok('users/jdoe2/x'));
assert.ok(!ok('users/other/x'));
assert.ok(!ok('users'));
for (const d of ['configs', 'datasets', 'archives']) {
  assert.ok(!ok(`users/jdoe/smart_curriculum_designer_${d}`));
  assert.ok(ok(`users/jdoe/smart_curriculum_designer_${d}/x`));
}
assert.ok(ok('jobs/a/out/file.md'));
assert.ok(!ok('jobs/a'));
assert.ok(!ok('jobs/b/out/file.md'));
assert.ok(!canDelete('jobs/b/x', [{ ...live, jobStatus: undefined }]).ok);
for (const s of ['FAILED', 'CANCELLED']) assert.ok(canDelete('jobs/c/x', [{ ...live, path: 'jobs/c', jobUuid: 'c', jobStatus: s }]).ok);

assert.ok(canDeleteRun(done).ok);
assert.ok(!canDeleteRun(live).ok);
assert.ok(!canDeleteRun(me).ok);
assert.ok(canDeleteRun({ ...done, jobStatus: 'CANCELLED' }).ok);

assert.match(deleteWarning('users/jdoe/smart_curriculum_designer_datasets/plants', roots)!, /photo set/);
assert.match(deleteWarning('users/jdoe/smart_curriculum_designer_configs/a.yaml', roots)!, /Saved courses/);
assert.equal(deleteWarning('users/jdoe/other/x', roots), null);
assert.equal(deleteWarning('users/zed/smart_curriculum_designer_datasets/x', roots), null);
// a job whose output dir was typed by hand (no job UUID in it) never becomes a root: not browsable as a run, not deletable
const custom: FileRoot = { kind: 'job', label: 'custom', path: 'users/jdoe', jobUuid: 'c', jobStatus: 'FINISHED' };
const shared: FileRoot = { kind: 'job', label: 'shared', path: 'jobs/common', jobUuid: 'd', jobStatus: 'FINISHED' };
assert.equal(canDeleteRun(custom).ok, false);
assert.equal(canDeleteRun(shared).ok, false);
assert.equal(canDelete('jobs/common/x', [shared]).ok, false);
assert.equal(canDelete('users/jdoe/x', [custom]).ok, false);
assert.equal(canDeleteRun({ kind: 'job', label: 'web', path: 'jobs/e/outputs', jobUuid: 'e', jobStatus: 'FINISHED' }).ok, true);
console.log('fileGuard ok');
