"use client";

/**
 * Sheet — the interaction that most defines whether an interface feels fluid.
 *
 * Four properties, in order of how much they matter:
 *
 * 1. **1:1 tracking with the grab offset respected.** The sheet stays glued to the
 *    finger from wherever it was grabbed. Snapping to centre on grab breaks the
 *    illusion instantly.
 * 2. **Interruptible.** A closing sheet that is grabbed again follows the finger
 *    immediately — it does not finish closing and then reopen. Framer Motion animates
 *    from the *presentation* value, which is what makes this work without a jump.
 * 3. **Momentum projection.** On release we project where the flick was heading
 *    (`current + project(velocity)`) and snap to the nearest detent, rather than
 *    snapping from the release point. A hard flick throws the sheet; a slow drag
 *    settles.
 * 4. **Rubber-banding at the top.** Dragging past the large detent resists
 *    progressively instead of stopping dead.
 *
 * Accessibility: focus is trapped while open and restored on close, `Escape`
 * dismisses, and the whole thing degrades to a cross-fade under reduced motion.
 */

import { AnimatePresence, motion, useMotionValue, type PanInfo } from "framer-motion";
import { useCallback, useEffect, useId, useRef, useState } from "react";

import {
  DETENTS,
  crossFade,
  nearest,
  prefersReducedMotion,
  project,
  rubberband,
  springSheet,
} from "@/lib/motion";

export type Detent = "medium" | "large";

interface SheetProps {
  open: boolean;
  onClose: () => void;
  title?: string;
  children: React.ReactNode;
  /** Which detents this sheet supports. A single detent disables snapping between sizes. */
  detents?: Detent[];
  initialDetent?: Detent;
  /** Set false for a non-blocking panel that should not dim the content behind it. */
  dimBackground?: boolean;
  footer?: React.ReactNode;
}

export function Sheet({
  open,
  onClose,
  title,
  children,
  detents = ["large"],
  initialDetent,
  dimBackground = true,
  footer,
}: SheetProps) {
  const titleId = useId();
  const panelRef = useRef<HTMLDivElement>(null);
  const previouslyFocused = useRef<HTMLElement | null>(null);
  const [detent, setDetent] = useState<Detent>(initialDetent ?? detents[0]!);
  const dragY = useMotionValue(0);
  const reduced = prefersReducedMotion();

  const heightFor = (which: Detent) => `${DETENTS[which] * 100}dvh`;

  /* ---------------------------------------------------------------- focus */
  useEffect(() => {
    if (!open) return;
    previouslyFocused.current = document.activeElement as HTMLElement | null;

    // Focus the panel itself, not its first control: focusing a destructive button
    // by default is how people delete things by pressing Enter.
    const timer = window.setTimeout(() => panelRef.current?.focus(), 30);
    const scrollLock = document.body.style.overflow;
    document.body.style.overflow = "hidden";

    return () => {
      window.clearTimeout(timer);
      document.body.style.overflow = scrollLock;
      previouslyFocused.current?.focus();
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        event.stopPropagation();
        onClose();
        return;
      }
      if (event.key !== "Tab" || !panelRef.current) return;

      // Focus trap: cycle within the panel so Tab cannot reach the page behind.
      const focusable = panelRef.current.querySelectorAll<HTMLElement>(
        'a[href], button:not([disabled]), textarea, input, select, [tabindex]:not([tabindex="-1"])',
      );
      if (!focusable.length) return;
      const first = focusable[0]!;
      const last = focusable[focusable.length - 1]!;
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };

    document.addEventListener("keydown", onKeyDown, true);
    return () => document.removeEventListener("keydown", onKeyDown, true);
  }, [open, onClose]);

  /* ---------------------------------------------------------------- drag */
  const onDrag = useCallback(
    (_event: PointerEvent, info: PanInfo) => {
      // Upward drags past the largest detent rubber-band rather than stopping hard.
      if (info.offset.y < 0) {
        dragY.set(-rubberband(-info.offset.y, window.innerHeight));
      } else {
        dragY.set(info.offset.y);
      }
    },
    [dragY],
  );

  const onDragEnd = useCallback(
    (_event: PointerEvent, info: PanInfo) => {
      const viewport = window.innerHeight;
      const currentTop = viewport * (1 - DETENTS[detent]);

      // Project the throw, then choose the nearest resting place — including "closed",
      // which is simply the detent at the bottom of the screen.
      const projected = currentTop + info.offset.y + project(info.velocity.y);
      const stops = [
        ...detents.map((which) => viewport * (1 - DETENTS[which])),
        viewport, // dismissed
      ];
      const target = nearest(projected, stops);

      dragY.set(0);

      if (target === viewport) {
        onClose();
        return;
      }
      const matched = detents.find(
        (which) => Math.abs(viewport * (1 - DETENTS[which]) - target) < 1,
      );
      if (matched) setDetent(matched);
    },
    [detent, detents, dragY, onClose],
  );

  return (
    <AnimatePresence>
      {open && (
        <div className="fixed inset-0 z-sheet flex items-end justify-center" role="presentation">
          {dimBackground && (
            <motion.div
              className="absolute inset-0 bg-scrim"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              transition={reduced ? crossFade : { duration: 0.24 }}
              onClick={onClose}
              aria-hidden="true"
            />
          )}

          <motion.div
            ref={panelRef}
            role="dialog"
            aria-modal="true"
            aria-labelledby={title ? titleId : undefined}
            tabIndex={-1}
            className="material-regular relative w-full max-w-content overflow-hidden rounded-t-xl outline-none"
            style={{ height: heightFor(detent), y: dragY }}
            initial={reduced ? { opacity: 0 } : { y: "100%" }}
            animate={reduced ? { opacity: 1 } : { y: 0 }}
            exit={reduced ? { opacity: 0 } : { y: "100%" }}
            transition={reduced ? crossFade : springSheet}
            drag={reduced ? false : "y"}
            dragElastic={0}
            dragMomentum={false}
            onDrag={onDrag}
            onDragEnd={onDragEnd}
          >
            {/* The grabber is the affordance that says "this is draggable". */}
            <div className="flex justify-center pt-2" aria-hidden="true">
              <div className="h-1 w-9 rounded-full bg-label-tertiary" />
            </div>

            {title && (
              <header className="hairline-b px-4 pb-3 pt-2 text-center">
                <h2 id={titleId} className="t-headline">
                  {title}
                </h2>
              </header>
            )}

            <div className="no-scrollbar h-full overflow-y-auto overscroll-contain px-4 pb-safe-bottom">
              {children}
            </div>

            {footer && (
              <div className="material-thin absolute inset-x-0 bottom-0 px-4 pb-safe-bottom pt-3">
                {footer}
              </div>
            )}
          </motion.div>
        </div>
      )}
    </AnimatePresence>
  );
}
