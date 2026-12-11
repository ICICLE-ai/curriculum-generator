// Self-check for the student pack index parser: node --experimental-strip-types src/utils/studentPacks.check.ts
import assert from 'node:assert/strict';
import { parseStudentPacks } from './studentPacks.ts';

const f = (p: string, b = 1) => ({ path: p, bytes: b });
const ok = (week: number, title: string, id = 'm') => ({ week, module_id: id, title, student: f('s.zip'), teacher: f('t.zip', 2), verified: 'exact' });

const out = parseStudentPacks([ok(3, 'B'), ok(1, 'Z'), ok(3, 'A'), null, 'x', { week: 2 }, { ...ok(2, 'bad'), student: { path: 's' } }, { ...ok(4, 'odd'), verified: 'zzz' }]);
assert.deepEqual(out.map((p) => `${p.week}${p.title}`), ['1Z', '3A', '3B', '4odd']);
assert.equal(out[0].teacher.bytes, 2);
assert.equal(out[3].verified, 'full');
for (const junk of [undefined, null, 5, 'x', {}, []]) assert.deepEqual(parseStudentPacks(junk), []);
console.log('studentPacks ok');
