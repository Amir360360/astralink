/**
 * Motion primitives.
 *
 * Apple describes springs with two designer-facing parameters rather than the
 * physics triplet: **damping** (how much it overshoots) and **response** (how quickly
 * it arrives). Framer Motion's `bounce` + `duration` spring API maps onto those
 * almost directly, so these presets are a translation rather than an approximation.
 *
 * The house rule: `bounce: 0` everywhere by default. Overshoot on a menu that merely
 * faded in feels wrong; overshoot on a card you *flicked* feels right. So bounce is
 * reserved for motion that a gesture actually threw.
 */

import type { Transition } from "framer-motion";

/** Critically damped. The default for anything not thrown by a gesture. */
export const springDefault: Transition = {
  type: "spring",
  bounce: 0,
  duration: 0.35,
};

/** Slight overshoot — only after a flick, drag-release or throw. */
export const springMomentum: Transition = {
  type: "spring",
  bounce: 0.2,
  duration: 0.35,
};

/** Sheets and drawers: a touch of bounce because they are always drag-driven. */
export const springSheet: Transition = {
  type: "spring",
  bounce: 0.18,
  duration: 0.3,
};

/** Shared-element / hero morph between a grid cell and a detail view. */
export const springHero: Transition = {
  type: "spring",
  bounce: 0,
  duration: 0.4,
};

/** The reduced-motion substitute: a short cross-fade, no displacement. */
export const crossFade: Transition = {
  type: "tween",
  ease: [0.32, 0.72, 0, 1],
  duration: 0.18,
};

export function prefersReducedMotion(): boolean {
  if (typeof window === "undefined") return false;
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

/** Pick a transition, honouring the user's motion preference. */
export function transition(spring: Transition = springDefault): Transition {
  return prefersReducedMotion() ? crossFade : spring;
}

/**
 * Project where a flick will come to rest.
 *
 * This is the exponential-decay form Apple ships in the *Designing Fluid Interfaces*
 * sample code — **not** the textbook `v²/2a`. Snapping to the nearest detent from the
 * *release point* ignores how hard the user threw it; projecting first is what makes a
 * flick feel like a throw.
 */
export function project(velocity: number, decelerationRate = 0.998): number {
  return ((velocity / 1000) * decelerationRate) / (1 - decelerationRate);
}

/** Nearest value in `points` to `value` — used with `project` to choose a detent. */
export function nearest(value: number, points: number[]): number {
  return points.reduce((best, point) =>
    Math.abs(point - value) < Math.abs(best - value) ? point : best,
  );
}

/**
 * Rubber-band resistance past a boundary.
 *
 * A hard stop reads as "frozen"; progressive resistance reads as "responsive, but
 * there is nothing more here".
 */
export function rubberband(overshoot: number, dimension: number, constant = 0.55): number {
  return (overshoot * dimension * constant) / (dimension + constant * Math.abs(overshoot));
}

/**
 * Convert a pointer release velocity into the *relative* initial velocity some
 * spring APIs expect: normalised by the distance still to travel.
 */
export function relativeVelocity(velocity: number, current: number, target: number): number {
  const distance = target - current;
  return distance === 0 ? 0 : velocity / distance;
}

/**
 * Commit-or-revert decision for a drag.
 *
 * Velocity **sign** decides, not position: a fast flick downward should dismiss a
 * sheet even when it is still 80 % open, because that is plainly what the user meant.
 * Position is only the tie-breaker for a slow drag with no clear intent.
 */
export function shouldCommit(
  offset: number,
  velocity: number,
  threshold: number,
  velocityThreshold = 400,
): boolean {
  if (Math.abs(velocity) > velocityThreshold) return velocity > 0;
  return offset > threshold;
}

/** Sheet detents as fractions of the viewport height. */
export const DETENTS = { medium: 0.52, large: 0.92 } as const;

/** Shared-element transition helpers for grid → detail. */
export const heroVariants = {
  initial: { opacity: 0, scale: 0.96 },
  animate: { opacity: 1, scale: 1, transition: springHero },
  exit: { opacity: 0, scale: 0.98, transition: crossFade },
};

/**
 * Enter and exit along the same path. A panel that slides in from the right must
 * dismiss to the right — in from the right and out the bottom reads as two unrelated
 * animations and leaves people unsure where the thing went.
 */
export function slideVariants(from: "right" | "left" | "bottom") {
  const offset = { right: { x: "100%" }, left: { x: "-100%" }, bottom: { y: "100%" } }[from];
  return {
    initial: { ...offset, opacity: 0.4 },
    animate: { x: 0, y: 0, opacity: 1, transition: springDefault },
    exit: { ...offset, opacity: 0.4, transition: springDefault },
  };
}

/**
 * Materialise rather than fade.
 *
 * Glass animates blur radius *and* scale together, so the surface reads as a real
 * material arriving instead of an opacity ramp.
 */
export const materialVariants = {
  initial: { opacity: 0, scale: 0.97, backdropFilter: "blur(0px)" },
  animate: {
    opacity: 1,
    scale: 1,
    backdropFilter: "blur(24px)",
    transition: springDefault,
  },
  exit: { opacity: 0, scale: 0.98, backdropFilter: "blur(0px)", transition: crossFade },
};
