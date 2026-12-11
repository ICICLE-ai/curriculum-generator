// First-visit tours: "seen" flags per browser (not per account, so a fresh incognito window sees them again)
const PREFIX = 'scd_tour_v1:'; // bump to show a rewritten tour to everyone again

export function tourDone(key: string): boolean {
  try {
    return localStorage.getItem(PREFIX + key) === 'done';
  } catch {
    return true; // storage blocked: don't start a tour on every page load
  }
}

export function markTourDone(key: string) {
  try {
    localStorage.setItem(PREFIX + key, 'done');
  } catch {
    // storage blocked: nothing to remember
  }
}

/** PageHeader's "Tour this page" button; App listens and starts the current page's tour. */
export const TOUR_EVENT = 'scd:tour';
export const requestPageTour = () => window.dispatchEvent(new Event(TOUR_EVENT));

export interface Box { top: number; left: number; width: number; height: number }

/** Where the popover goes: right of, below, above, then left of the target; centred with no target. Always on screen. */
export function placePopover(t: Box | null, pop: { width: number; height: number }, vw: number, vh: number, gap = 12) {
  const m = 12;
  const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(v, Math.max(lo, hi)));
  if (!t) return { top: clamp((vh - pop.height) / 2, m, vh), left: clamp((vw - pop.width) / 2, m, vw) };
  const options = [
    { top: t.top, left: t.left + t.width + gap, fits: t.left + t.width + gap + pop.width <= vw - m },
    { top: t.top + t.height + gap, left: t.left, fits: t.top + t.height + gap + pop.height <= vh - m },
    { top: t.top - gap - pop.height, left: t.left, fits: t.top - gap - pop.height >= m },
    { top: t.top, left: t.left - gap - pop.width, fits: t.left - gap - pop.width >= m },
  ];
  // shortcut: when nothing fits (huge target) the popover overlaps it, bottom-right; fine for our page sections
  const o = options.find((x) => x.fits) ?? { top: vh, left: vw };
  return { top: clamp(o.top, m, vh - pop.height - m), left: clamp(o.left, m, vw - pop.width - m) };
}
