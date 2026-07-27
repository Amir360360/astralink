"use client";

/**
 * Shared furniture for the settings sub-pages.
 *
 * These eight screens all have the same shape — a back-titled navigation bar, one or
 * more grouped cards, and a save or empty state — so the layout lives here rather than
 * being copy-pasted eight times. The API calls stay in the individual pages, because
 * that is the part that actually differs.
 */

import Link from "next/link";
import type { ReactNode } from "react";

import { NavigationBar } from "@/components/layout/Chrome";
import { Spinner } from "@/components/ui/primitives";

export function SettingsScreen({
  title,
  backLabel,
  children,
  backHref = "/settings",
}: {
  title: string;
  backLabel: string;
  children: ReactNode;
  backHref?: string;
}) {
  return (
    <>
      <NavigationBar title={title} back={{ href: backHref, label: backLabel }} />
      <div className="pb-10">{children}</div>
    </>
  );
}

export function Group({
  title,
  footnote,
  children,
}: {
  title?: string;
  footnote?: string;
  children: ReactNode;
}) {
  return (
    <section className="px-4 pb-5">
      {title && (
        <h2 className="pb-1 pt-4 text-footnote font-semibold uppercase tracking-wide text-label-secondary">
          {title}
        </h2>
      )}
      <div className="rounded-md bg-elevated px-4">{children}</div>
      {footnote && <p className="px-1 pt-2 text-footnote text-label-secondary">{footnote}</p>}
    </section>
  );
}

/** A person row with a trailing action, used by the blocked / muted / close-friends lists. */
export function PersonRow({
  href,
  avatar,
  primary,
  secondary,
  action,
}: {
  href?: string;
  avatar: ReactNode;
  primary: ReactNode;
  secondary?: ReactNode;
  action?: ReactNode;
}) {
  const body = (
    <>
      {avatar}
      <span className="min-w-0 flex-1">
        <span className="block truncate text-callout font-medium">{primary}</span>
        {secondary && (
          <span className="block truncate text-footnote text-label-secondary">{secondary}</span>
        )}
      </span>
    </>
  );

  return (
    <div className="hairline-b flex items-center gap-3 py-2.5 last:after:hidden">
      {href ? (
        <Link href={href} className="pressable flex min-w-0 flex-1 items-center gap-3">
          {body}
        </Link>
      ) : (
        <span className="flex min-w-0 flex-1 items-center gap-3">{body}</span>
      )}
      {action}
    </div>
  );
}

/** Consistent loading / error / empty handling so no screen invents its own. */
export function AsyncBoundary({
  isLoading,
  error,
  isEmpty,
  emptyState,
  children,
}: {
  isLoading: boolean;
  error?: unknown;
  isEmpty?: boolean;
  emptyState?: ReactNode;
  children: ReactNode;
}) {
  if (isLoading) {
    return (
      <div className="flex justify-center py-16">
        <Spinner size={22} />
      </div>
    );
  }
  if (error) {
    return (
      <p role="alert" className="px-6 py-16 text-center text-callout text-red-text">
        {error instanceof Error ? error.message : "Something went wrong."}
      </p>
    );
  }
  if (isEmpty) return <>{emptyState}</>;
  return <>{children}</>;
}

/** Inline success/error line for forms. Announced, so it is not purely visual. */
export function StatusLine({ tone, children }: { tone: "ok" | "error"; children: ReactNode }) {
  return (
    <p
      role="status"
      aria-live="polite"
      className={`pt-2 text-footnote ${tone === "ok" ? "text-green-text" : "text-red-text"}`}
    >
      {children}
    </p>
  );
}
