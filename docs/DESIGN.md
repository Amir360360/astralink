# AstraSocial — Design System

The design language is Apple's: calm, spacious, content-first. Depth comes from translucency
and shadow, never from clutter. Motion is physical — springs that start from the current
on-screen value, inherit the user's velocity, and can be grabbed and reversed at any instant.

Everything in this document is implemented in `frontend/src/styles/tokens.css` and the
primitives under `frontend/src/components/ui/`. If a value appears in a component but not
here, that is a bug in the component.

---

## 1. Principles

1. **Content is the interface.** Chrome is translucent and gets out of the way. Content
   scrolls *under* the nav bar and tab bar, never inside a shrunken box between them.
2. **Respond on press, not on release.** Every interactive element gives feedback on
   `pointerdown`. A 100 ms `scale(0.97)` is the house tap.
3. **Interruptible always.** No animation locks input. Sheets, story cards, and the reel
   scroller can be grabbed mid-flight and reversed.
4. **One accent, many neutrals.** A single vivid gradient carries all emphasis; everything
   else is a neutral with semantic meaning.
5. **Motion serves comprehension.** If an animation does not explain where something came
   from or where it went, it should not exist.
6. **Reduced motion is a first-class path,** not a disabled state. It swaps physics for
   cross-fades and keeps every affordance.

---

## 2. Colour

Semantic tokens only. A component never references a raw hex or a numbered grey — it asks for
`--label-secondary` or `--bg-elevated`. This is what makes the light/dark switch total.

### Foundation greys

Neutral scale in OKLCH for perceptually even steps, exposed as `--grey-{50…950}`.
Components do not use these directly; the semantic layer maps onto them.

### Semantic tokens

| Token | Light | Dark (true black OLED) | Use |
| --- | --- | --- | --- |
| `--bg-base` | `#F2F2F7` | `#000000` | App background behind everything |
| `--bg-elevated` | `#FFFFFF` | `#0A0A0C` | Cards, sheets, list rows |
| `--bg-grouped` | `#F2F2F7` | `#08080A` | Grouped settings background |
| `--label-primary` | `rgb(0 0 0 / .92)` | `rgb(255 255 255 / .96)` | Titles, body |
| `--label-secondary` | `rgb(60 60 67 / .74)` | `rgb(235 235 245 / .60)` | Captions, metadata |
| `--label-tertiary` | `rgb(60 60 67 / .30)` | `rgb(235 235 245 / .30)` | Placeholders |
| `--label-quaternary` | `rgb(60 60 67 / .18)` | `rgb(235 235 245 / .16)` | Disabled glyphs |
| `--fill-primary` | `rgb(120 120 128 / .20)` | `rgb(120 120 128 / .36)` | Filled controls |
| `--fill-secondary` | `rgb(120 120 128 / .16)` | `rgb(120 120 128 / .32)` | Segmented track |
| `--fill-tertiary` | `rgb(118 118 128 / .12)` | `rgb(118 118 128 / .24)` | Input backgrounds |
| `--separator` | `rgb(60 60 67 / .29)` | `rgb(84 84 88 / .60)` | Hairline over content |
| `--separator-opaque` | `#C6C6C8` | `#38383A` | Full-bleed list divider |

The `1px` hairline is really `0.5px` on `≥2×` displays, achieved with a scaled pseudo-element
so it stays crisp instead of blurring. `--separator-strong` (`#8E8E93` / `#6B6B6E`) exists for
boundaries that actually carry meaning; the ordinary hairline is decorative and exempt under
WCAG 1.4.11.

> **Where we deviate from iOS on purpose**
>
> Apple's `secondaryLabel` is 60 % opacity. At 60 % it measures **3.30:1** on our app
> background — below the 4.5:1 that WCAG 2.2 AA requires for body text. Secondary text here
> carries real content (captions, timestamps, metrics), not decoration, so ours is 74 %.
> `scripts/contrast_check.mjs` enforces it in CI.

### Accent

```css
--accent-1: oklch(0.68 0.19 calc(var(--accent-h) - 12));  /* iOS blue   */
--accent-2: oklch(0.60 0.21 var(--accent-h));             /* indigo     */
--accent-3: oklch(0.62 0.23 calc(var(--accent-h) + 44));  /* violet     */
--accent-gradient: linear-gradient(135deg, var(--accent-1), var(--accent-2) 55%, var(--accent-3));

/* A separate, darker accent for surfaces that carry white text. */
--accent-fill: oklch(0.56 0.21 var(--accent-h));          /* 0.52 in dark mode */
```

Users pick their own accent hue; the app writes `--accent-h` on `:root` and the stops are
derived in OKLCH, which holds chroma and lightness steady across hues — so no user-chosen
colour can produce unreadable text.

**Why there are two accents.** A hue light enough to read as a *link* on a black background
is far too light to sit *underneath* white text. At the default hue the dark-theme link
colour measures 6.99:1 as text but only **2.83:1** as a button background. One token cannot
do both jobs, so `--accent-2` is for text and `--accent-fill` is for filled surfaces —
and in dark mode they move in *opposite* directions: the text accent brightens, the fill
accent darkens.

### Semantic status

`--green #30D158` · `--orange #FF9F0A` · `--red #FF453A` · `--yellow #FFD60A` ·
`--teal #40C8E0`. Each has a `-quiet` variant at 12 % for backgrounds.

Those vivid values are for **fills, dots and glyphs**. As *text* on a light surface they
fail — `#30D158` on white is 2.0:1 — so status text uses `--green-text #1E7A34`,
`--orange-text #B25000`, `--red-text #D70015`. In dark mode the vivid values already clear
4.5:1 and the `-text` tokens alias them.

Every foreground/background pair the app can actually render is contrast-checked to
**WCAG 2.2 AA** (≥ 4.5:1 body text, ≥ 3:1 large text and meaningful UI boundaries), in both
themes, by `scripts/contrast_check.mjs` — which runs in CI. It composites alpha against the
background before measuring; comparing an unblended translucent label against a background
reports a contrast nobody ever sees. Thirty pairs, all passing. The script also records which
pairs are deliberately *not* checked, and why.

---

## 3. Materials

Four tiers, matching Apple's vocabulary. Each is a class in `tokens.css`.

| Tier | Blur | Background (light) | Use |
| --- | --- | --- | --- |
| `.material-ultrathin` | `blur(12px) saturate(160%)` | `rgb(255 255 255 / .44)` | Overlay chips on media |
| `.material-thin` | `blur(20px) saturate(180%)` | `rgb(255 255 255 / .62)` | Tab bar, nav bar |
| `.material-regular` | `blur(24px) saturate(180%)` | `rgb(255 255 255 / .78)` | Sheets, popovers |
| `.material-thick` | `blur(32px) saturate(140%)` | `rgb(255 255 255 / .92)` | Modals, alerts |

Rules that keep glass legible:

* **Never stack a light material on a light material.** Two translucent layers turn text to
  mush. A sheet inside a sheet dims the parent instead.
* **Bigger surfaces read as thicker** — a full-width sheet uses more blur and a deeper shadow
  than a small chip.
* Each material carries a **bright hairline on its top edge**
  (`border-top: 1px solid rgb(255 255 255 / .40)`) — light catching the material.
* **Vibrancy for text over glass:** slightly heavier weight and `+0.006em` tracking rather
  than flat grey, which disappears over busy photos.
* **Scroll edge effect, not a divider.** Where content meets floating chrome, a masked
  gradient fades it out. No 1px line under the header.
* `@media (prefers-reduced-transparency: reduce)` drops the blur and raises opacity to ~0.98.

---

## 4. Typography

```css
--font-sans: -apple-system, "SF Pro Display", "SF Pro Text", "Inter var", Inter, system-ui, sans-serif;
--font-fa:   "Vazirmatn", var(--font-sans);
--font-mono: ui-monospace, "SF Mono", "JetBrains Mono", monospace;
```

Persian text uses Vazirmatn; `html[lang="fa"]` swaps `--font-sans` wholesale so mixed
paragraphs never fall back mid-sentence.

### Type ramp

Tracking is size-specific — a single `letter-spacing` is wrong somewhere. Large text needs
negative tracking; small text needs a touch positive.

| Role | Size / Line | Weight | Tracking |
| --- | --- | --- | --- |
| LargeTitle | 34 / 41 | 700 | `-0.024em` |
| Title1 | 28 / 34 | 700 | `-0.020em` |
| Title2 | 22 / 28 | 700 | `-0.016em` |
| Title3 | 20 / 25 | 600 | `-0.012em` |
| Headline | 17 / 22 | 600 | `-0.006em` |
| Body | 17 / 22 | 400 | `-0.004em` |
| Callout | 16 / 21 | 400 | `0` |
| Subhead | 15 / 20 | 400 | `0` |
| Footnote | 13 / 18 | 400 | `+0.004em` |
| Caption1 | 12 / 16 | 400 | `+0.006em` |
| Caption2 | 11 / 13 | 400 | `+0.008em` |

`font-variant-numeric: tabular-nums` on all counters, timestamps and metrics so numbers do
not jitter as they tick. `font-feature-settings: "ss01", "cv01"` where the face supports it.

Sizes are declared in `rem` against a `100%` root so the browser's text-size setting scales
the layout with the text. Spacing that surrounds text uses `em`, so a larger font gets
proportionally larger padding rather than a cramped box.

---

## 5. Space & shape

4 pt grid: `--space-1: 4px` … `--space-16: 64px`. Nothing is a magic number.

Radii: `--r-sm 10px` · `--r-md 14px` · `--r-lg 20px` · `--r-xl 28px` · `--r-full 999px`.

**Continuous "squircle" corners.** Where the browser supports it we use the real thing:

```css
.squircle { border-radius: var(--r-lg); corner-shape: superellipse(4); }
@supports not (corner-shape: superellipse(4)) {
  .squircle { /* fall back to an SVG mask on large surfaces, plain radius on small */ }
}
```

Safe areas: every fixed surface pads with `env(safe-area-inset-*)`. The tab bar is
`calc(50px + env(safe-area-inset-bottom))` tall, not a guessed 83px.

---

## 6. Motion

**Springs only for anything a user can touch.** Two parameters, in Apple's designer-facing
terms rather than mass/stiffness/damping:

| Interaction | Damping | Response | Notes |
| --- | --- | --- | --- |
| Default UI (fade, reveal, reposition) | `1.0` | `0.35 s` | Critically damped, no overshoot |
| Momentum release (flick, throw, drag-end) | `0.8` | `0.35 s` | Bounce **only** because a gesture carried momentum |
| Sheet / drawer | `0.8` | `0.30 s` | Detents at medium/large |
| Rotation | `0.8` | `0.40 s` | |
| Shared-element (grid → detail) | `1.0` | `0.40 s` | Hero morph |

Framer Motion's `bounce` + `duration` spring API maps onto this directly:
`{ type: "spring", bounce: 0, duration: 0.35 }` is the house default.

### The rules that make it feel alive

* **Animate from the presentation value.** On interruption, read the live transform and start
  the new spring there. Starting from the target value is what causes visible jumps.
* **Hand off velocity.** When a drag ends, the spring's initial velocity is the pointer's
  release velocity. This removes the seam between dragging and animating.
* **Project momentum, don't snap from the release point:**

  ```ts
  const project = (v: number, d = 0.998) => (v / 1000) * d / (1 - d);
  const target = nearestDetent(currentY + project(releaseVelocityY));
  ```

  This is the exponential-decay form Apple ships, not the textbook `v²/2a`.
* **Decide reverse-vs-commit on velocity sign, not position.** A fast flick down closes a
  sheet even if it is still 80 % open.
* **Rubber-band at boundaries** with progressive resistance, never a hard stop:

  ```ts
  const rubberband = (over: number, dim: number, c = 0.55) =>
    (over * dim * c) / (dim + c * Math.abs(over));
  ```
* **Decompose 2D into independent X and Y springs** — one spring on a 2D distance desyncs.
* **Enter and exit along the same path.** A panel that slides in from the right dismisses to
  the right. `transform-origin` is set to the triggering element so menus and sheets grow out
  of the thing you tapped.
* **Materialize, don't fade.** Glass surfaces animate blur radius *and* scale together on
  enter, so they read as a material arriving rather than an opacity ramp.
* Only `transform` and `opacity` are animated. `will-change` is set just before motion and
  removed after, never left on.

### Progressive image reveal

`skeleton shimmer → blurhash canvas → sharp image`, cross-faded over 240 ms. The blurhash
arrives in the JSON payload, so the gradient is painted before any image bytes exist.

### Reduced motion

`@media (prefers-reduced-motion: reduce)` replaces every slide, spring and parallax with a
180 ms opacity cross-fade, removes all overshoot, and disables the story parallax and the
shimmer loop. Direct-manipulation drags still track 1:1 — that is feedback, not decoration.

---

## 7. Components

Primitives in `components/ui/`, each with a documented prop surface, keyboard behaviour and
ARIA contract.

| Component | Behaviour highlights |
| --- | --- |
| `NavigationBar` | Large-title collapse driven by scroll position; translucent thin material; scroll-edge mask |
| `TabBar` | Thin material, safe-area aware, SF-style icons, badge with tabular numerals |
| `Sheet` | Detents (medium `52%` / large `92%`), grabber, drag-to-dismiss with momentum projection, focus trap, parent dimming |
| `ContextMenu` | Long-press or right-click, blur-behind, source-anchored scale origin, arrow-key navigation |
| `SegmentedControl` | Sliding thumb spring; roving tabindex |
| `Toggle` / `Slider` | 1:1 tracking; haptic-like scale on thumb press |
| `Toast` | Bottom-anchored, stacked, swipe-to-dismiss, `role="status"` |
| `ActionSheet` / `Alert` | Thick material, destructive actions in `--red`, `Escape` cancels |
| `PullToRefresh` | Rubber-banded, spinner appears past threshold, velocity-projected release |
| `Bubble` | Message bubble with tail, grouped timestamps, tail only on the last of a run |
| `TypingDots` | Three dots, staggered spring; hidden under reduced motion in favour of text |
| `Waveform` | Voice-note waveform from precomputed peaks, scrubbable |
| `StoryRing` | Conic-gradient ring, unseen = accent gradient, seen = `--fill-primary` |
| `Composer` | Camera-style capture, crop, filter strip, caption with @/# autocomplete |
| `VirtualList` | Windowed rendering, dynamic heights, scroll anchoring for chat history |
| `Avatar`, `Badge`, `Chip`, `Skeleton`, `EmptyState`, `Spinner` | The small, high-frequency pieces |

### Screens

Onboarding · Auth (login / signup / 2FA) · Home Feed · Reels · Explore · Search · Post Detail
· Comments Sheet · Composer · Stories Viewer · Story Composer · Profile (grid / reels /
tagged) · Edit Profile · Followers · Chat List · Chat Room · Channel View · Group Info &
Members · Call · Notifications · Settings (+ sub-pages) · Saved Collections · Insights ·
Admin Dashboard · 404 / Empty / Error / Offline.

---

## 8. Internationalisation & RTL

* Locales: `en` (LTR) and `fa` (RTL). `dir` is set on `<html>` from the locale.
* **Logical properties everywhere** — `margin-inline-start`, `padding-inline-end`,
  `inset-inline-start`. No `left`/`right` in component CSS. Mirroring is then free.
* Directional glyphs (back chevron, send arrow) flip with `[dir="rtl"] &  { scale: -1 1 }`.
  Non-directional glyphs (play, checkmark, clock) must **not** flip.
* Numbers and dates go through `Intl.NumberFormat` / `Intl.DateTimeFormat` with the active
  locale and the user's timezone, so Persian users get Persian digits and the Jalali-aware
  relative times they expect.
* Bidi safety: user-generated text is wrapped in an isolate (`unicode-bidi: isolate`) so a
  Persian username cannot reorder the English UI around it.
* Message bubbles align by *chat* direction, while their text aligns by *content* direction —
  a Persian message in an English UI still reads right-to-left inside its own bubble.

---

## 9. Accessibility

Target: **WCAG 2.2 AA**, verified in CI.

* Every interactive element is a real `<button>`/`<a>` or has an explicit role, name and
  keyboard handler. Focus order follows visual order.
* Visible focus ring: `outline: 2px solid var(--accent-1); outline-offset: 2px`, shown for
  `:focus-visible` so mouse users are not distracted.
* Touch targets ≥ 44 × 44 px, achieved with padding or a pseudo-element, not by inflating the
  visual size.
* Modals and sheets trap focus, restore it on close, and set `aria-modal`.
* Live regions: new messages announce politely; errors assertively.
* **Alt text is enforced** — the composer blocks publishing an image without alt text or an
  explicit "no description needed" acknowledgement.
* Media has captions/controls; nothing autoplays with sound.
* The whole app is operable at 200 % zoom and with `prefers-contrast: more`.
* Screen-reader labels are localised, including live-region announcements.
