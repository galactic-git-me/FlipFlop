"use client";

import { useCallback, useEffect, useRef, useState, type PointerEvent as ReactPointerEvent, type ReactNode } from "react";
import { Check, SkipForward, Undo2, X } from "lucide-react";

export type SwipeDecision = "approve" | "reject";

type Pending<T> = { item: T; decision: SwipeDecision; timer: ReturnType<typeof setTimeout> };

export type SwipeReviewProps<T> = {
  title: string;
  items: T[];
  keyOf: (item: T) => string | number;
  /** The visual under review. Only the top card is rendered, so it may hold a WebGL viewer. */
  renderCard: (item: T) => ReactNode;
  /** Name and context shown under the card. */
  caption: (item: T) => ReactNode;
  /** Called once the undo window passes (or immediately when the deck closes). */
  onDecide: (item: T, decision: SwipeDecision) => void | Promise<void>;
  onClose: () => void;
  approveLabel?: string;
  rejectLabel?: string;
  /** "card": drag anywhere. "handle": drag only the caption bar, so a 3D viewer can orbit. */
  dragMode?: "card" | "handle";
  undoMs?: number;
};

const SWIPE_DISTANCE_PX = 110;
const DEFAULT_UNDO_MS = 4000;
const TYPING_TARGETS = "input, textarea, select, [contenteditable='true']";
const NO_DRAG_TARGETS = "button, a, input, select, textarea, [data-no-swipe]";

export default function SwipeReview<T>({
  title, items, keyOf, renderCard, caption, onDecide, onClose,
  approveLabel = "Approve", rejectLabel = "Reject", dragMode = "card", undoMs = DEFAULT_UNDO_MS,
}: SwipeReviewProps<T>) {
  const [queue, setQueue] = useState<T[]>(items);
  const [pending, setPending] = useState<Pending<T>[]>([]);
  const [dragX, setDragX] = useState(0);
  const [dragging, setDragging] = useState(false);
  const [errors, setErrors] = useState<string[]>([]);
  const [saved, setSaved] = useState(0);
  const pendingRef = useRef<Pending<T>[]>([]);
  const dragStart = useRef<number | null>(null);
  const onDecideRef = useRef(onDecide);
  onDecideRef.current = onDecide;

  const commit = useCallback(async (entry: Pending<T>) => {
    clearTimeout(entry.timer);
    pendingRef.current = pendingRef.current.filter(item => item !== entry);
    setPending(pendingRef.current);
    try {
      await onDecideRef.current(entry.item, entry.decision);
      setSaved(count => count + 1);
    } catch (error) {
      setErrors(current => [...current, error instanceof Error ? error.message : "Could not save a decision"]);
    }
  }, []);

  const decide = useCallback((decision: SwipeDecision) => {
    const item = queue[0];
    if (item === undefined) return;
    const entry: Pending<T> = { item, decision, timer: setTimeout(() => void commit(entry), undoMs) };
    pendingRef.current = [...pendingRef.current, entry];
    setPending(pendingRef.current);
    setQueue(current => current.slice(1));
    setDragX(0);
  }, [queue, undoMs, commit]);

  const skip = useCallback(() => {
    setQueue(current => (current.length > 1 ? [...current.slice(1), current[0]] : current));
    setDragX(0);
  }, []);

  const undo = useCallback(() => {
    const entry = pendingRef.current[pendingRef.current.length - 1];
    if (!entry) return;
    clearTimeout(entry.timer);
    pendingRef.current = pendingRef.current.slice(0, -1);
    setPending(pendingRef.current);
    setQueue(current => [entry.item, ...current]);
  }, []);

  const close = useCallback(() => {
    // Nothing is lost by closing early: anything still inside its undo window is saved now.
    for (const entry of [...pendingRef.current]) void commit(entry);
    onClose();
  }, [commit, onClose]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if ((event.target as HTMLElement | null)?.closest?.(TYPING_TARGETS)) return;
      if (event.key === "ArrowRight") { event.preventDefault(); decide("approve"); }
      else if (event.key === "ArrowLeft") { event.preventDefault(); decide("reject"); }
      else if (event.key === "ArrowDown" || event.key.toLowerCase() === "s") { event.preventDefault(); skip(); }
      else if (event.key.toLowerCase() === "z" || event.key === "Backspace") { event.preventDefault(); undo(); }
      else if (event.key === "Escape") { event.preventDefault(); close(); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [decide, skip, undo, close]);

  // Closing the deck by any route (e.g. navigating away) must still save pending decisions.
  useEffect(() => () => { for (const entry of [...pendingRef.current]) void commit(entry); }, [commit]);

  const onPointerDown = (event: ReactPointerEvent<HTMLDivElement>) => {
    const target = event.target as HTMLElement;
    if (target.closest(NO_DRAG_TARGETS)) return;
    if (dragMode === "handle" && !target.closest("[data-swipe-handle]")) return;
    dragStart.current = event.clientX;
    setDragging(true);
    event.currentTarget.setPointerCapture?.(event.pointerId);
  };
  const onPointerMove = (event: ReactPointerEvent<HTMLDivElement>) => {
    if (dragStart.current !== null) setDragX(event.clientX - dragStart.current);
  };
  const endDrag = (event: ReactPointerEvent<HTMLDivElement>, cancelled: boolean) => {
    if (dragStart.current === null) return;
    const distance = event.clientX - dragStart.current;
    dragStart.current = null;
    setDragging(false);
    if (!cancelled && Math.abs(distance) >= SWIPE_DISTANCE_PX) decide(distance > 0 ? "approve" : "reject");
    else setDragX(0);
  };

  const top = queue[0];
  const approveStrength = Math.max(0, Math.min(1, dragX / SWIPE_DISTANCE_PX));
  const rejectStrength = Math.max(0, Math.min(1, -dragX / SWIPE_DISTANCE_PX));
  const lastPending = pending[pending.length - 1];

  return (
    <div role="dialog" aria-modal="true" aria-label={title} className="fixed inset-0 z-50 flex flex-col items-center bg-slate-950/95 p-4 text-slate-100 backdrop-blur">
      <header className="flex w-full max-w-xl items-center justify-between gap-3 py-2">
        <div>
          <h2 className="text-lg font-semibold">{title}</h2>
          <p role="status" className="text-xs text-slate-400">
            {queue.length} to review · {pending.length} saving · {saved} saved
          </p>
        </div>
        <button type="button" onClick={close} className="rounded border border-white/25 px-3 py-1.5 text-sm hover:bg-white/10">Done</button>
      </header>

      <div className="relative mt-2 w-full max-w-xl flex-1">
        {top === undefined ? (
          <div className="flex h-full min-h-80 flex-col items-center justify-center gap-3 rounded-2xl border border-white/15 text-center text-slate-300">
            <p className="text-lg">{pending.length ? "Saving your last decisions…" : "All reviewed."}</p>
            {lastPending && <button type="button" onClick={undo} className="rounded border border-white/25 px-4 py-2 text-sm">Undo last decision</button>}
          </div>
        ) : (
          <>
            {queue.length > 1 && <div aria-hidden="true" className="absolute inset-x-4 top-3 bottom-0 rounded-2xl border border-white/10 bg-slate-900/70" />}
            <div
              data-testid="swipe-card"
              onPointerDown={onPointerDown}
              onPointerMove={onPointerMove}
              onPointerUp={event => endDrag(event, false)}
              onPointerCancel={event => endDrag(event, true)}
              style={{ transform: `translateX(${dragX}px) rotate(${dragX / 18}deg)`, transition: dragging ? "none" : "transform 180ms ease-out", touchAction: dragMode === "card" ? "pan-y" : "auto" }}
              className={`relative flex h-full min-h-80 flex-col overflow-hidden rounded-2xl border-2 border-white/20 bg-slate-900 shadow-2xl ${dragMode === "card" ? "cursor-grab active:cursor-grabbing" : ""}`}
            >
              <div key={keyOf(top)} className="relative min-h-0 flex-1 bg-slate-950">{renderCard(top)}</div>
              <div data-swipe-handle className={`px-4 py-3 text-sm ${dragMode === "handle" ? "cursor-grab bg-slate-800 active:cursor-grabbing" : "bg-slate-900"}`}>
                {caption(top)}
                {dragMode === "handle" && <p className="mt-1 text-[11px] text-slate-400">Drag this bar left or right, or use the buttons and arrow keys. The model above can be rotated freely.</p>}
              </div>
              <span aria-hidden="true" style={{ opacity: approveStrength }} className="pointer-events-none absolute left-4 top-4 -rotate-12 rounded-md border-4 border-emerald-400 px-3 py-1 text-2xl font-black uppercase text-emerald-400">{approveLabel}</span>
              <span aria-hidden="true" style={{ opacity: rejectStrength }} className="pointer-events-none absolute right-4 top-4 rotate-12 rounded-md border-4 border-rose-400 px-3 py-1 text-2xl font-black uppercase text-rose-400">{rejectLabel}</span>
            </div>
          </>
        )}
      </div>

      <div className="flex w-full max-w-xl items-center justify-center gap-4 py-4">
        <button type="button" onClick={() => decide("reject")} disabled={top === undefined} aria-label={`${rejectLabel} (left arrow)`} className="flex h-16 w-16 items-center justify-center rounded-full border-2 border-rose-400 text-rose-300 hover:bg-rose-400/10 disabled:opacity-30"><X aria-hidden="true" className="h-7 w-7" /></button>
        <button type="button" onClick={skip} disabled={queue.length < 2} aria-label="Skip for now (down arrow)" className="flex h-12 w-12 items-center justify-center rounded-full border border-white/30 text-slate-300 hover:bg-white/10 disabled:opacity-30"><SkipForward aria-hidden="true" className="h-5 w-5" /></button>
        <button type="button" onClick={undo} disabled={!lastPending} aria-label="Undo last decision (Z)" className="flex h-12 w-12 items-center justify-center rounded-full border border-white/30 text-slate-300 hover:bg-white/10 disabled:opacity-30"><Undo2 aria-hidden="true" className="h-5 w-5" /></button>
        <button type="button" onClick={() => decide("approve")} disabled={top === undefined} aria-label={`${approveLabel} (right arrow)`} className="flex h-16 w-16 items-center justify-center rounded-full border-2 border-emerald-400 text-emerald-300 hover:bg-emerald-400/10 disabled:opacity-30"><Check aria-hidden="true" className="h-7 w-7" /></button>
      </div>
      <p className="pb-1 text-xs text-slate-500">← {rejectLabel.toLowerCase()} · → {approveLabel.toLowerCase()} · ↓ skip · Z undo · decisions save after {Math.round(undoMs / 1000)}s unless undone</p>
      {errors.length > 0 && (
        <div role="alert" className="mt-1 max-w-xl text-xs text-rose-200">{errors.length} decision{errors.length === 1 ? "" : "s"} could not be saved: {errors[errors.length - 1]}</div>
      )}
    </div>
  );
}
