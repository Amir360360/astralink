#!/usr/bin/env node
/**
 * WCAG 2.2 AA contrast checker for the design palette.
 *
 * Every foreground/background pair that the app can actually produce is checked in both
 * themes. This runs in CI because a contrast regression is a one-character change in a
 * token file and is otherwise completely invisible in review — nobody eyeballs a hex
 * diff and notices that secondary text just dropped to 4.2:1.
 *
 * The thresholds are the real ones: 4.5:1 for body text, 3:1 for large text and for
 * non-text UI boundaries (WCAG 1.4.3 and 1.4.11).
 *
 *   node scripts/contrast_check.mjs
 */

const AA_BODY = 4.5;
const AA_LARGE = 3.0;
const AA_UI = 3.0;

/* ------------------------------------------------------------------ colour maths */

/** Parse #rgb, #rrggbb, rgb(...) and rgb(... / alpha) into {r,g,b,a} in 0–255 / 0–1. */
function parseColour(input) {
  const value = input.trim();

  if (value.startsWith("#")) {
    const hex = value.slice(1);
    const expand = hex.length === 3 ? [...hex].map((c) => c + c).join("") : hex;
    return {
      r: parseInt(expand.slice(0, 2), 16),
      g: parseInt(expand.slice(2, 4), 16),
      b: parseInt(expand.slice(4, 6), 16),
      a: expand.length === 8 ? parseInt(expand.slice(6, 8), 16) / 255 : 1,
    };
  }

  const match = value.match(
    /rgba?\(\s*([\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)\s*(?:[/,]\s*([\d.]+%?))?\s*\)/i,
  );
  if (!match) throw new Error(`Cannot parse colour: ${input}`);

  let alpha = 1;
  if (match[4] !== undefined) {
    alpha = match[4].endsWith("%") ? parseFloat(match[4]) / 100 : parseFloat(match[4]);
  }
  return { r: +match[1], g: +match[2], b: +match[3], a: alpha };
}

/**
 * Composite a translucent foreground over an opaque background.
 *
 * This step is the whole reason a naive checker gives wrong answers: almost every label
 * colour in the palette has an alpha channel, and comparing the *unblended* value against
 * the background reports a contrast the user never actually sees.
 */
function composite(foreground, background) {
  const alpha = foreground.a;
  return {
    r: foreground.r * alpha + background.r * (1 - alpha),
    g: foreground.g * alpha + background.g * (1 - alpha),
    b: foreground.b * alpha + background.b * (1 - alpha),
    a: 1,
  };
}

function relativeLuminance({ r, g, b }) {
  const channel = (value) => {
    const c = value / 255;
    return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
  };
  return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);
}

function contrastRatio(foreground, background) {
  const bg = parseColour(background);
  const fg = composite(parseColour(foreground), bg);
  const l1 = relativeLuminance(fg);
  const l2 = relativeLuminance(bg);
  const [lighter, darker] = l1 > l2 ? [l1, l2] : [l2, l1];
  return (lighter + 0.05) / (darker + 0.05);
}

/* ------------------------------------------------------------------ the palette */
// Mirrors frontend/src/styles/tokens.css. The accent stops are the sRGB equivalents of
// the OKLCH values at the default hue — OKLCH cannot be evaluated in plain Node.

const THEMES = {
  light: {
    "bg-base": "#f2f2f7",
    "bg-elevated": "#ffffff",
    "bg-inset": "#e9e9ee",
    "label-primary": "rgb(0 0 0 / 0.92)",
    // 0.74, not iOS's 0.60 — at 0.60 this is 3.30:1 and fails AA for body text.
    "label-secondary": "rgb(60 60 67 / 0.74)",
    "label-tertiary": "rgb(60 60 67 / 0.30)",
    separator: "rgb(60 60 67 / 0.29)",
    "separator-opaque": "#c6c6c8",
    "separator-strong": "#8e8e93",
    "accent-1": "#3b6ff5",
    "accent-2": "#4f4fd9",
    "accent-3": "#9b4fe0",
    "accent-fill": "#4646cc",
    "green-text": "#1e7a34",
    "red-text": "#d70015",
    "orange-text": "#b25000",
  },
  dark: {
    "bg-base": "#000000",
    "bg-elevated": "#0a0a0c",
    "bg-inset": "#16161a",
    "label-primary": "rgb(255 255 255 / 0.96)",
    "label-secondary": "rgb(235 235 245 / 0.60)",
    "label-tertiary": "rgb(235 235 245 / 0.30)",
    separator: "rgb(84 84 88 / 0.60)",
    "separator-opaque": "#38383a",
    "separator-strong": "#6b6b6e",
    "accent-1": "#6d9bff",
    "accent-2": "#8f8dff",
    "accent-3": "#c88cff",
    // Darker than accent-2 on purpose: white text needs 4.5:1 against it.
    "accent-fill": "#4f4bc9",
    "green-text": "#30d158",
    "red-text": "#ff453a",
    "orange-text": "#ff9f0a",
  },
};

/** Pairs the app can actually render, with the standard each must meet. */
const PAIRS = [
  // Body text.
  { fg: "label-primary", bg: "bg-base", need: AA_BODY, what: "body text on app background" },
  { fg: "label-primary", bg: "bg-elevated", need: AA_BODY, what: "body text on a card" },
  { fg: "label-primary", bg: "bg-inset", need: AA_BODY, what: "body text on an inset" },

  // Secondary text is the pair most likely to regress, because it is the most tempting
  // to lighten "just a little" for aesthetics.
  { fg: "label-secondary", bg: "bg-base", need: AA_BODY, what: "secondary text on app background" },
  { fg: "label-secondary", bg: "bg-elevated", need: AA_BODY, what: "secondary text on a card" },

  // Links and interactive text.
  { fg: "accent-2", bg: "bg-base", need: AA_BODY, what: "link on app background" },
  { fg: "accent-2", bg: "bg-elevated", need: AA_BODY, what: "link on a card" },

  // Status text. The vivid --green / --orange are for fills and glyphs; text uses the
  // -text variants, because #30d158 on white is only 2.0:1.
  { fg: "red-text", bg: "bg-elevated", need: AA_BODY, what: "error text" },
  { fg: "green-text", bg: "bg-elevated", need: AA_BODY, what: "success text" },
  { fg: "orange-text", bg: "bg-elevated", need: AA_BODY, what: "warning text" },

  // White text on a filled accent surface — buttons, message bubbles, badges.
  { fg: "#ffffff", bg: "accent-fill", need: AA_BODY, what: "label on an accent button" },

  // Non-text UI. WCAG 1.4.11 wants 3:1 for anything required to identify a component or
  // its state. A boundary that carries meaning uses --separator-strong.
  { fg: "separator-strong", bg: "bg-elevated", need: AA_UI, what: "meaningful boundary" },
  { fg: "accent-1", bg: "bg-base", need: AA_UI, what: "focus ring on app background" },
  { fg: "accent-1", bg: "bg-elevated", need: AA_UI, what: "focus ring on a card" },

  // Placeholders are content the reader has to parse, so they use --label-secondary and
  // are held to the body standard rather than the large-text exemption.
  { fg: "label-secondary", bg: "bg-elevated", need: AA_BODY, what: "input placeholder" },
];

/**
 * Deliberately not checked, with the reasoning recorded so the omission is a decision
 * rather than an oversight:
 *
 * · **--separator / --separator-opaque hairlines.** WCAG 1.4.11 exempts purely decorative
 *   elements. A list row is identified by its content, not by the line beneath it, and
 *   removing every hairline would leave the interface fully usable. Under
 *   `prefers-contrast: more` tokens.css promotes them to `currentColor` anyway.
 * · **--label-tertiary / --label-quaternary.** Used only for disabled glyphs and
 *   decorative marks, which 1.4.3 exempts. Any *content* at these values is a bug — the
 *   placeholder pair above is the check that catches the most likely instance.
 * · **Text over media.** Contrast there depends on the photograph, so it cannot be
 *   verified statically; the components put white text on a gradient scrim or an
 *   ultrathin material instead of directly on the image.
 */

/* ------------------------------------------------------------------ run */
let failures = 0;
let checks = 0;

for (const [themeName, tokens] of Object.entries(THEMES)) {
  console.log(`\n${themeName}`);
  console.log("─".repeat(64));

  for (const pair of PAIRS) {
    const fg = tokens[pair.fg] ?? pair.fg;
    const bg = tokens[pair.bg] ?? pair.bg;
    const ratio = contrastRatio(fg, bg);
    const pass = ratio >= pair.need;
    checks += 1;
    if (!pass) failures += 1;

    const mark = pass ? "✅" : "❌";
    console.log(
      `  ${mark} ${ratio.toFixed(2).padStart(5)}:1  (needs ${pair.need.toFixed(1)})  ${pair.what}`,
    );
  }
}

console.log(`\n${checks} pairs checked, ${failures} failing.`);

if (failures > 0) {
  console.error(
    "\nContrast check failed. Adjust the token in frontend/src/styles/tokens.css and\n" +
      "mirror the change in the THEMES table at the top of this script.\n",
  );
  process.exit(1);
}
console.log("All pairs meet WCAG 2.2 AA.\n");
