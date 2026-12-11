// Self-check for fieldsTool, the page helper's only way to change a form: node --experimental-strip-types src/utils/assistant/screen.check.ts
import assert from 'node:assert/strict';
import { fieldsTool } from './screen.ts';

const form: Record<string, unknown> = {};
const tool = fieldsTool('set_x', 'test', {
  name: { type: 'string', maxLength: 5, set: (v) => (form.name = v) },
  mode: { type: 'string', enum: ['a', 'b'], set: (v) => (form.mode = v) },
  gpus: { type: 'integer', minimum: 0, maximum: 4, set: (v) => (form.gpus = v) },
  on: { type: 'boolean', set: (v) => (form.on = v) },
});

assert.deepEqual(tool.run({ fields: { name: ' ab ', gpus: 2, on: true } }), { ok: true, changed: ['name', 'gpus', 'on'] });
assert.deepEqual(form, { name: 'ab', gpus: 2, on: true });

// all or nothing: one bad field changes nothing
const bad = tool.run({ fields: { name: 'ok', gpus: 9 } });
assert.equal(bad.ok, false);
assert.equal(form.name, 'ab');

for (const fields of [{ secret: 'x' }, { name: 'toolong' }, { name: '   ' }, { mode: 'c' }, { gpus: 1.5 }, { gpus: '2' }, { on: 'yes' }]) {
  assert.equal(tool.run({ fields }).ok, false, JSON.stringify(fields));
}
assert.equal(tool.run({}).ok, false);
assert.equal(tool.run({ fields: [] }).ok, false);
assert.equal((tool.definition.function.parameters as { required: string[] }).required[0], 'fields');
console.log('screen.check OK');
