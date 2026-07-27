"use client";

/**
 * NavigationBar and TabBar — the translucent chrome.
 *
 * The large-title collapse is the detail that makes this feel like a native
 * navigation stack: the title starts big and inline with the content, then shrinks
 * into the bar as you scroll. Driven by `useScroll` rather than a scroll listener, so
 * it runs on the compositor and does not thrash layout.
 *
 * Content scrolls *under* both bars. Where it meets them, a masked gradient fades it
 * out — a scroll edge effect rather than a 1px divider, which is what Apple does and
 * what keeps the chrome feeling like a floating layer instead of a hard boundary.
 */

import { motion, useScroll, useTransform } from "framer-motion";
import Link from "next/link";
import { usePathname } from "next/navigation";

import { prefersReducedMotion } from "@/lib/motion";

/* ==================================================================== NavigationBar */
interface NavigationBarProps {
  title: string;
  /** Renders the collapsing large title above the content. */
  largeTitle?: boolean;
  back?: { href: string; label: string };
  trailing?: React.ReactNode;
  leading?: React.ReactNode;
}

export function NavigationBar({ title, largeTitle, back, trailing, leading }: NavigationBarProps) {
  const { scrollY } = useScroll();
  const reduced = prefersReducedMotion();

  // The inline title fades in exactly as the large title scrolls out — the two are
  // one continuous movement, not two independent fades.
  const compactOpacity = useTransform(scrollY, [24, 56], [0, 1]);
  const largeOpacity = useTransform(scrollY, [0, 44], [1, 0]);
  const largeScale = useTransform(scrollY, [0, 44], [1, 0.92]);

  return (
    <>
      <header
        className="material-thin sticky top-0 z-nav flex items-center gap-1 px-2 pt-safe-top"
        style={{ height: "calc(var(--nav-height) + var(--safe-top))" }}
      >
        <div className="flex min-w-0 flex-1 items-center gap-1">
          {back ? (
            <Link
              href={back.href}
              aria-label={back.label}
              className="pressable grid h-11 w-11 place-items-center rounded-full text-accent-2"
            >
              {/* Directional glyph: mirrors in RTL. */}
              <svg width="22" height="22" viewBox="0 0 24 24" fill="none" className="flip-rtl" aria-hidden="true">
                <path d="M15 5l-7 7 7 7" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </Link>
          ) : (
            leading
          )}
        </div>

        <motion.h1
          className="t-headline min-w-0 truncate px-1 text-center"
          style={largeTitle && !reduced ? { opacity: compactOpacity } : undefined}
        >
          {title}
        </motion.h1>

        <div className="flex min-w-0 flex-1 items-center justify-end gap-1">{trailing}</div>
      </header>

      {largeTitle && (
        <motion.div
          className="px-4 pb-2 pt-3"
          style={
            reduced
              ? undefined
              : { opacity: largeOpacity, scale: largeScale, transformOrigin: "left center" }
          }
          // The compact title in the bar carries the accessible heading, so this
          // decorative duplicate is hidden from assistive tech.
          aria-hidden="true"
        >
          <span className="t-large-title block">{title}</span>
        </motion.div>
      )}
    </>
  );
}

/* ==================================================================== TabBar */
type TabKey = "home" | "explore" | "reels" | "chats" | "profile";

interface TabBarProps {
  labels: Record<TabKey, string>;
  unreadChats?: number;
  unreadNotifications?: number;
  avatarUrl?: string | null;
}

const TABS: { key: TabKey; href: string }[] = [
  { key: "home", href: "/" },
  { key: "explore", href: "/explore" },
  { key: "reels", href: "/reels" },
  { key: "chats", href: "/chats" },
  { key: "profile", href: "/me" },
];

export function TabBar({ labels, unreadChats = 0, avatarUrl }: TabBarProps) {
  const pathname = usePathname();

  return (
    <nav
      className="material-thin fixed inset-x-0 bottom-0 z-nav flex items-stretch justify-around pb-safe-bottom"
      style={{ height: "calc(var(--tab-height) + var(--safe-bottom))" }}
      aria-label={labels.home}
    >
      {TABS.map((tab) => {
        const active = tab.href === "/" ? pathname === "/" : pathname.startsWith(tab.href);
        const badge = tab.key === "chats" ? unreadChats : 0;

        return (
          <Link
            key={tab.key}
            href={tab.href}
            aria-label={labels[tab.key]}
            aria-current={active ? "page" : undefined}
            className="pressable relative grid flex-1 place-items-center"
          >
            <span className={active ? "text-label" : "text-label-tertiary"}>
              {tab.key === "profile" && avatarUrl ? (
                <img
                  src={avatarUrl}
                  alt=""
                  width={26}
                  height={26}
                  className={`h-[26px] w-[26px] rounded-full object-cover ${
                    active ? "ring-2 ring-label" : ""
                  }`}
                />
              ) : (
                <TabIcon tab={tab.key} filled={active} />
              )}
            </span>

            {badge > 0 && (
              <span
                className="absolute end-[22%] top-[18%] min-w-[18px] rounded-full bg-red-text px-1 text-center text-caption-2 font-semibold text-white"
                aria-label={`${badge}`}
              >
                {badge > 99 ? "99+" : badge}
              </span>
            )}
          </Link>
        );
      })}
    </nav>
  );
}

/**
 * SF-style glyphs. Outline when inactive, filled when active — the same weight
 * distinction Apple uses, and a shape cue rather than colour alone (which matters for
 * colour-blind users and satisfies WCAG 1.4.1).
 */
function TabIcon({ tab, filled }: { tab: TabKey; filled: boolean }) {
  const common = {
    width: 26,
    height: 26,
    viewBox: "0 0 24 24",
    "aria-hidden": true as const,
    fill: filled ? "currentColor" : "none",
    stroke: "currentColor",
    strokeWidth: filled ? 0 : 1.9,
    strokeLinecap: "round" as const,
    strokeLinejoin: "round" as const,
  };

  switch (tab) {
    case "home":
      return (
        <svg {...common}>
          <path d="M3 10.2 12 3l9 7.2V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z" />
        </svg>
      );
    case "explore":
      return (
        <svg {...common}>
          <circle cx="11" cy="11" r="7.2" />
          <path d="M16.5 16.5 21 21" strokeWidth="1.9" stroke="currentColor" fill="none" />
        </svg>
      );
    case "reels":
      return (
        <svg {...common}>
          <rect x="3" y="3" width="18" height="18" rx="4.5" />
          <path d="M10 8.6v6.8l5.5-3.4z" fill={filled ? "var(--bg-base)" : "currentColor"} stroke="none" />
        </svg>
      );
    case "chats":
      return (
        <svg {...common}>
          <path d="M21 11.6c0 4.2-4 7.6-9 7.6a10 10 0 0 1-2.6-.34L4.5 21l1.3-3.6A7.1 7.1 0 0 1 3 11.6C3 7.4 7 4 12 4s9 3.4 9 7.6z" />
        </svg>
      );
    default:
      return (
        <svg {...common}>
          <circle cx="12" cy="8.4" r="3.9" />
          <path d="M4.6 20.2c0-3.6 3.3-6.2 7.4-6.2s7.4 2.6 7.4 6.2" />
        </svg>
      );
  }
}
