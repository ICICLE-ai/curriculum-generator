import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { placePopover, type Box } from '../../utils/tour';
import type { TourStep } from './steps';

const PAD = 8; // spotlight margin around the target
// How long to wait for a target to render: after a tab switch (main tour), or on a page already shown (page tours)
const FIND_MS = 1500;
const PAGE_FIND_MS = 300;

interface TourProps {
  steps: TourStep[];
  /** Page tours skip steps whose target isn't on screen; the main tour shows them centred instead. */
  skipMissing?: boolean;
  activeTab: string;
  setTab: (tab: string) => void;
  onClose: () => void;
}

/** Dimmed screen, a spotlight on one control at a time, and a popover with Back / Next / Skip. */
export const Tour: React.FC<TourProps> = ({ steps, skipMissing, activeTab, setTab, onClose }) => {
  const [i, setI] = useState(0);
  const [rect, setRect] = useState<Box | null>(null);
  const [ready, setReady] = useState(false);
  const [pos, setPos] = useState({ top: 0, left: 0 });
  const dir = useRef(1);
  const target = useRef<HTMLElement | null>(null);
  const popRef = useRef<HTMLDivElement>(null);
  const primaryRef = useRef<HTMLButtonElement>(null);
  const step = steps[i];
  const last = i === steps.length - 1;

  const go = useCallback(
    (d: number) => {
      dir.current = d;
      const n = i + d;
      if (n >= steps.length) onClose();
      else if (n >= 0) setI(n);
    },
    [i, steps.length, onClose]
  );

  const measure = useCallback(() => {
    const r = target.current?.isConnected ? target.current.getBoundingClientRect() : null;
    setRect(r ? { top: r.top - PAD, left: r.left - PAD, width: r.width + 2 * PAD, height: r.height + 2 * PAD } : null);
  }, []);

  // Each step: go to its page, then wait for its target to appear
  useEffect(() => {
    if (step.tab && step.tab !== activeTab) setTab(step.tab);
    setReady(false);
    target.current = null;
    setRect(null);
    if (!step.target) {
      setReady(true);
      return;
    }
    const t0 = performance.now();
    let raf = 0;
    const find = () => {
      const el = document.querySelector<HTMLElement>(`[data-tour="${step.target}"]`);
      if (el && el.getClientRects().length) {
        target.current = el;
        el.scrollIntoView?.({ block: 'nearest' });
        measure();
        setReady(true);
      } else if (performance.now() - t0 < (skipMissing ? PAGE_FIND_MS : FIND_MS)) {
        raf = requestAnimationFrame(find);
      } else if (skipMissing) {
        const n = i + dir.current; // keep going the way the educator was going
        if (n >= steps.length) onClose();
        else setI(n < 0 ? i + 1 : n);
      } else {
        setReady(true); // main tour: explain it centred rather than point at nothing
      }
    };
    find();
    return () => cancelAnimationFrame(raf);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once per step; activeTab changes must not restart it
  }, [i]);

  // Follow the target when the page scrolls, resizes or reflows
  useEffect(() => {
    if (!ready || !target.current) return;
    const id = window.setInterval(measure, 400);
    window.addEventListener('resize', measure);
    window.addEventListener('scroll', measure, true);
    return () => {
      window.clearInterval(id);
      window.removeEventListener('resize', measure);
      window.removeEventListener('scroll', measure, true);
    };
  }, [ready, measure]);

  useLayoutEffect(() => {
    const p = popRef.current;
    if (p) setPos(placePopover(rect, { width: p.offsetWidth, height: p.offsetHeight }, window.innerWidth, window.innerHeight));
  }, [rect, i, ready]);

  useEffect(() => {
    if (ready) primaryRef.current?.focus();
  }, [ready, i]);

  // Give focus back to where it was when the tour ends
  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    return () => before?.focus?.();
  }, []);

  const clickTarget = () => {
    target.current?.click();
    go(1);
  };

  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === 'Escape') onClose();
    else if (e.key === 'ArrowRight' && !step.click) go(1);
    else if (e.key === 'ArrowLeft') go(-1);
    else if (e.key === 'Tab') {
      // keep focus inside the popover: the page behind it is blocked
      const els = popRef.current?.querySelectorAll<HTMLElement>('button');
      if (!els?.length) return;
      const first = els[0], end = els[els.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); end.focus(); }
      else if (!e.shiftKey && document.activeElement === end) { e.preventDefault(); first.focus(); }
    }
  };

  // Clicks anywhere are blocked, except on the highlighted control during a "click it" step
  const onBlockerClick = (e: React.MouseEvent) => {
    if (!step.click || !rect) return;
    const inside = e.clientX >= rect.left && e.clientX <= rect.left + rect.width && e.clientY >= rect.top && e.clientY <= rect.top + rect.height;
    if (inside) clickTarget();
  };

  return (
    <div className="tour-root" onKeyDown={onKey}>
      <div className={`tour-blocker${rect ? '' : ' tour-blocker-dim'}${step.click && rect ? ' tour-blocker-click' : ''}`} onClick={onBlockerClick} aria-hidden="true" />
      {rect && <div className="tour-spot" style={{ top: rect.top, left: rect.left, width: rect.width, height: rect.height }} aria-hidden="true" />}
      <div
        ref={popRef}
        className="tour-pop"
        role="dialog"
        aria-modal="true"
        aria-labelledby="tour-title"
        aria-describedby="tour-body"
        style={{ top: pos.top, left: pos.left, visibility: ready ? 'visible' : 'hidden' }}
      >
        <p className="tour-count">Step {i + 1} of {steps.length}</p>
        <h2 id="tour-title" className="tour-title">{step.title}</h2>
        <p id="tour-body" className="tour-body">{step.body}</p>
        <p className="sr-only" aria-live="polite">{ready ? `Step ${i + 1} of ${steps.length}: ${step.title}` : ''}</p>
        {step.click && rect && <p className="tour-hint">Click the highlighted button to continue.</p>}
        <div className="tour-actions">
          {!last && <button type="button" className="btn btn-sm btn-ghost" onClick={onClose}>Skip tour</button>}
          <span className="tour-spacer" />
          {i > 0 && <button type="button" className="btn btn-sm btn-secondary" onClick={() => go(-1)}>Back</button>}
          {step.click && rect ? (
            <button ref={primaryRef} type="button" className="btn btn-sm btn-primary" onClick={clickTarget}>Do it for me</button>
          ) : (
            <button ref={primaryRef} type="button" className="btn btn-sm btn-primary" onClick={() => go(1)}>{last ? 'Finish' : 'Next'}</button>
          )}
        </div>
      </div>
    </div>
  );
};
