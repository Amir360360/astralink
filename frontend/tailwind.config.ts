/**
 * Tailwind is used as a layout and spacing utility layer only. Every colour, radius,
 * shadow and type step maps to a CSS custom property from `tokens.css` — so the
 * theme switch, the per-user accent and the reduced-transparency fallbacks all work
 * without Tailwind knowing anything about them.
 *
 * Concretely: `bg-elevated` compiles to `background: var(--bg-elevated)`, not to a
 * baked hex. If a utility here contains a literal colour, that is a bug.
 */
import type { Config } from "tailwindcss";

const config: Config = {
  content: ["./src/**/*.{ts,tsx,mdx}", "./src/app/**/*.{ts,tsx}"],
  darkMode: ["class", '[data-theme="dark"]'],
  theme: {
    extend: {
      colors: {
        base: "var(--bg-base)",
        elevated: "var(--bg-elevated)",
        grouped: "var(--bg-grouped)",
        inset: "var(--bg-inset)",
        label: {
          DEFAULT: "var(--label-primary)",
          secondary: "var(--label-secondary)",
          tertiary: "var(--label-tertiary)",
          quaternary: "var(--label-quaternary)",
          inverse: "var(--label-inverse)",
        },
        fill: {
          DEFAULT: "var(--fill-primary)",
          secondary: "var(--fill-secondary)",
          tertiary: "var(--fill-tertiary)",
          quaternary: "var(--fill-quaternary)",
        },
        separator: {
          DEFAULT: "var(--separator)",
          opaque: "var(--separator-opaque)",
          strong: "var(--separator-strong)",
        },
        accent: {
          1: "var(--accent-1)",
          2: "var(--accent-2)",
          3: "var(--accent-3)",
          // Darker sibling for surfaces that carry white text — see tokens.css.
          fill: "var(--accent-fill)",
          quiet: "var(--accent-quiet)",
          on: "var(--on-accent)",
        },
        green: "var(--green)",
        orange: "var(--orange)",
        red: "var(--red)",
        yellow: "var(--yellow)",
        teal: "var(--teal)",
        // Text variants: the vivid values fail 4.5:1 as text on a light surface.
        "green-text": "var(--green-text)",
        "orange-text": "var(--orange-text)",
        "red-text": "var(--red-text)",
        // 12%-alpha tints for informational banners. These have to be declared here and
        // not only in tokens.css: a CSS variable with no Tailwind mapping ships the
        // variable and generates no utility class, so `bg-orange-quiet` silently does
        // nothing and the build still succeeds.
        "green-quiet": "var(--green-quiet)",
        "orange-quiet": "var(--orange-quiet)",
        "red-quiet": "var(--red-quiet)",
        scrim: "var(--scrim)",
      },
      backgroundImage: {
        accent: "var(--accent-gradient)",
        "accent-fill": "var(--accent-fill-gradient)",
      },
      borderRadius: {
        xs: "var(--r-xs)",
        sm: "var(--r-sm)",
        md: "var(--r-md)",
        lg: "var(--r-lg)",
        xl: "var(--r-xl)",
        full: "var(--r-full)",
      },
      boxShadow: {
        1: "var(--shadow-1)",
        2: "var(--shadow-2)",
        3: "var(--shadow-3)",
        sheet: "var(--shadow-sheet)",
      },
      spacing: {
        // The 4pt grid, addressable from utilities.
        1: "var(--space-1)",
        2: "var(--space-2)",
        3: "var(--space-3)",
        4: "var(--space-4)",
        5: "var(--space-5)",
        6: "var(--space-6)",
        8: "var(--space-8)",
        10: "var(--space-10)",
        12: "var(--space-12)",
        16: "var(--space-16)",
        nav: "var(--nav-height)",
        tab: "var(--tab-height)",
        "safe-top": "var(--safe-top)",
        "safe-bottom": "var(--safe-bottom)",
      },
      maxWidth: {
        content: "var(--content-max)",
      },
      fontFamily: {
        sans: "var(--font-sans)",
        fa: "var(--font-fa)",
        mono: "var(--font-mono)",
      },
      fontSize: {
        // Paired with their leading and tracking, because hierarchy is all three
        // together — never size alone.
        "large-title": ["var(--text-large-title)", { lineHeight: "var(--leading-large-title)", letterSpacing: "var(--tracking-large-title)", fontWeight: "700" }],
        "title-1": ["var(--text-title-1)", { lineHeight: "var(--leading-title-1)", letterSpacing: "var(--tracking-title-1)", fontWeight: "700" }],
        "title-2": ["var(--text-title-2)", { lineHeight: "var(--leading-title-2)", letterSpacing: "var(--tracking-title-2)", fontWeight: "700" }],
        "title-3": ["var(--text-title-3)", { lineHeight: "var(--leading-title-3)", letterSpacing: "var(--tracking-title-3)", fontWeight: "600" }],
        headline: ["var(--text-headline)", { lineHeight: "var(--leading-headline)", letterSpacing: "var(--tracking-headline)", fontWeight: "600" }],
        body: ["var(--text-body)", { lineHeight: "var(--leading-body)", letterSpacing: "var(--tracking-body)" }],
        callout: ["var(--text-callout)", { lineHeight: "var(--leading-callout)", letterSpacing: "var(--tracking-callout)" }],
        subhead: ["var(--text-subhead)", { lineHeight: "var(--leading-subhead)", letterSpacing: "var(--tracking-subhead)" }],
        footnote: ["var(--text-footnote)", { lineHeight: "var(--leading-footnote)", letterSpacing: "var(--tracking-footnote)" }],
        caption: ["var(--text-caption-1)", { lineHeight: "var(--leading-caption)", letterSpacing: "var(--tracking-caption)" }],
        "caption-2": ["var(--text-caption-2)", { lineHeight: "var(--leading-caption)", letterSpacing: "var(--tracking-caption)" }],
      },
      zIndex: {
        sticky: "var(--z-sticky)",
        nav: "var(--z-nav)",
        sheet: "var(--z-sheet)",
        modal: "var(--z-modal)",
        toast: "var(--z-toast)",
        tooltip: "var(--z-tooltip)",
      },
      transitionTimingFunction: {
        out: "var(--ease-out)",
        in: "var(--ease-in)",
        spring: "var(--ease-spring)",
      },
      transitionDuration: {
        fast: "var(--duration-fast)",
        base: "var(--duration-base)",
        slow: "var(--duration-slow)",
      },
      keyframes: {
        "typing-dot": {
          "0%, 60%, 100%": { transform: "translateY(0)", opacity: "0.4" },
          "30%": { transform: "translateY(-3px)", opacity: "1" },
        },
      },
      animation: {
        "typing-dot": "typing-dot 1.2s ease-in-out infinite",
      },
    },
  },
  // Logical properties everywhere: `ps-4` is padding-inline-start, so RTL mirroring
  // is free rather than a second stylesheet.
  corePlugins: {
    preflight: false, // tokens.css owns the reset
  },
  plugins: [],
};

export default config;
