// Self-check for tour placement and flags: node --experimental-strip-types src/utils/tour.check.ts
import assert from 'node:assert/strict';

const store = new Map<string, string>();
(globalThis as { localStorage?: unknown }).localStorage = { getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => store.set(k, v) };
const { markTourDone, placePopover, tourDone } = await import('./tour.ts');

const pop = { width: 300, height: 150 };
// sidebar item: goes to the right, top-aligned
assert.deepEqual(placePopover({ top: 100, left: 10, width: 200, height: 40 }, pop, 1200, 800), { top: 100, left: 222 });
// full-width input at the bottom: right and below don't fit, so above
assert.deepEqual(placePopover({ top: 700, left: 20, width: 1160, height: 60 }, pop, 1200, 800), { top: 538, left: 20 });
// no target: centred
assert.deepEqual(placePopover(null, pop, 1200, 800), { top: 325, left: 450 });
// huge target: still fully on screen
const p = placePopover({ top: 0, left: 0, width: 1200, height: 800 }, pop, 1200, 800);
assert.ok(p.top >= 12 && p.top + 150 <= 788 && p.left >= 12 && p.left + 300 <= 1188);
// tiny viewport: never negative
assert.deepEqual(placePopover(null, pop, 200, 100), { top: 12, left: 12 });

assert.equal(tourDone('main'), false);
markTourDone('main');
assert.equal(tourDone('main'), true);
assert.equal(tourDone('config'), false);
console.log('tour.check OK');
