#!/usr/bin/env node
/**
 * Catch Tailwind utility classes that generate no CSS.
 *
 * The bug this exists to prevent is quiet and survives every other check. A design token
 * declared in `tokens.css` — say `--orange-quiet` — is a real CSS custom property, so
 * writing `className="bg-orange-quiet"` is valid TypeScript, passes ESLint, and builds
 * successfully. But unless that token is *also* mapped in `tailwind.config.ts`, Tailwind
 * has never heard of the utility and emits no rule for it. The variable ships, the class
 * does nothing, and the element renders with no background. Nothing fails.
 *
 * So: pull every colour-ish utility class out of the source, and assert the compiled CSS
 * actually contains a rule for it.
 *
 *   node scripts/check_tailwind_classes.mjs           # expects frontend/.next to exist
 *
 * Exits non-zero on the first unmapped class, with the file that used it.
 */

import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative } from "node:path";

const ROOT = new URL("..", import.meta.url).pathname;
const SOURCE_DIR = join(ROOT, "frontend/src");
const CSS_DIR = join(ROOT, "frontend/.next/static/css");

/**
 * Prefixes whose value comes from the theme rather than from a fixed scale. A typo in
 * `p-4` is caught by it visibly not spacing; a typo in `bg-*` looks like nothing at all.
 */
const PREFIXES = [
  "bg",
  "text",
  "border",
  "ring",
  "ring-offset",
  "divide",
  "outline",
  "fill",
  "stroke",
  "shadow",
  "from",
  "via",
  "to",
  "decoration",
  "accent",
  "caret",
  "placeholder",
];

/** Names Tailwind ships itself. We are only interested in project tokens. */
const BUILT_IN = new Set([
  "inherit", "current", "transparent", "black", "white", "auto", "none",
  "left", "right", "center", "start", "end", "justify", "top", "bottom",
  "clip", "ellipsis", "wrap", "nowrap", "balance", "pretty",
  "xs", "sm", "base", "md", "lg", "xl", "2xl", "3xl", "4xl", "5xl", "6xl", "7xl",
  "solid", "dashed", "dotted", "double", "hidden", "inner",
  "0", "1", "2", "4", "8", "px",
]);

function walk(dir) {
  const out = [];
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    if (statSync(full).isDirectory()) out.push(...walk(full));
    // Only TS/TSX. Stylesheets *declare* tokens rather than consume utilities, so scanning
    // them would report every `--fill-tertiary:` declaration as a missing `fill-tertiary`.
    else if (/\.tsx?$/.test(full)) out.push(full);
  }
  return out;
}

function loadCss() {
  let files;
  try {
    files = readdirSync(CSS_DIR).filter((name) => name.endsWith(".css"));
  } catch {
    console.error(
      `No compiled CSS at ${relative(ROOT, CSS_DIR)}.\n` +
        `Run \`npm run build\` in frontend/ first — this check reads the real output rather\n` +
        `than re-implementing Tailwind's resolution rules.`,
    );
    process.exit(2);
  }
  return files.map((name) => readFileSync(join(CSS_DIR, name), "utf8")).join("\n");
}

const css = loadCss();
const sources = walk(SOURCE_DIR);

/**
 * Class names only ever appear inside a string. Rather than scanning raw text — which
 * matches identifiers, CSS custom-property names and anything else hyphen-shaped — pull out
 * whole string and template literals, then treat each whitespace-separated word as a
 * candidate. A candidate must look like a complete class from end to end.
 */
const STRINGS = /"([^"\\]*(?:\\.[^"\\]*)*)"|'([^'\\]*(?:\\.[^'\\]*)*)'|`([^`\\]*(?:\\.[^`\\]*)*)`/g;
const WHOLE_CLASS = /^(?:[a-z0-9-]+:)*[a-z][a-z0-9]*(?:-[a-z0-9]+)*$/;

const used = new Map(); // class -> first file that used it

for (const file of sources) {
  const text = readFileSync(file, "utf8");
  for (const literal of text.matchAll(STRINGS)) {
    const body = literal[1] ?? literal[2] ?? literal[3] ?? "";
    // Template interpolations are runtime values; drop them rather than guess.
    if (body.includes("var(") || body.includes("--")) continue;

    for (const word of body.split(/[\s${}()]+/)) {
      if (!word || word.includes("[")) continue; // arbitrary values always emit
      if (!WHOLE_CLASS.test(word)) continue;

      const bare = word.includes(":") ? word.slice(word.lastIndexOf(":") + 1) : word;
      const prefix = PREFIXES.find(
        (p) => bare.startsWith(`${p}-`) && bare.length > p.length + 1,
      );
      if (!prefix) continue;

      const name = bare.slice(prefix.length + 1);
      if (BUILT_IN.has(name)) continue;
      if (/^\d/.test(name)) continue; // numeric scale, e.g. inset-0 — not a token
      if (!used.has(bare)) used.set(bare, file);
    }
  }
}

/**
 * A generated utility appears in the stylesheet with its literal selector, and Tailwind
 * escapes the variant separator: `focus:shadow-2` becomes `.focus\:shadow-2:focus{…}`.
 * So the full class is matched, variants included — stripping them first would look for
 * `.shadow-2` and wrongly report a class that only ever appears in a variant.
 */
const missing = [];
for (const [className, file] of used) {
  const selector = `.${className.replace(/([:.\/[\]])/g, "\\$1")}`;
  const present =
    css.includes(`${selector}{`) ||
    css.includes(`${selector},`) ||
    css.includes(`${selector}:`) ||
    css.includes(`${selector} `);
  if (!present) missing.push({ className, file: relative(ROOT, file) });
}

console.log(`Checked ${used.size} theme-derived utility classes across ${sources.length} files.`);

if (missing.length === 0) {
  console.log("All of them produce a rule in the compiled CSS.");
  process.exit(0);
}

console.error(`\n${missing.length} class(es) generate no CSS:\n`);
for (const { className, file } of missing) {
  console.error(`  ${className}`);
  console.error(`    used in ${file}`);
}
console.error(
  `\nUsually this means the token exists in src/styles/tokens.css but was never mapped in\n` +
    `tailwind.config.ts. Declaring the variable is not enough: without the mapping Tailwind\n` +
    `emits no utility, so the class silently does nothing and the build still succeeds.`,
);
process.exit(1);
