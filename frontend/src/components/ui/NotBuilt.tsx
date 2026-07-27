"use client";

/**
 * Honest placeholder for a screen that is not built yet.
 *
 * This exists instead of either (a) linking to a 404, or (b) quietly removing the nav item.
 * Both are worse: a 404 from your own UI is a defect, and hiding the entry point hides the
 * intended shape of the product. A screen that says plainly "the API is there, the interface
 * is not" is the accurate thing to show.
 *
 * Every screen using this is listed in docs/ROADMAP.md with the endpoints that already work.
 */

import { NavigationBar } from "@/components/layout/Chrome";
import { useT } from "@/hooks";
import { API_BASE } from "@/lib/api";

export function NotBuilt({
  title,
  endpoints,
  backHref = "/settings",
}: {
  title: string;
  /** The API endpoints that already exist for this screen. */
  endpoints: string[];
  backHref?: string;
}) {
  const { t } = useT();
  return (
    <>
      <NavigationBar title={title} back={{ href: backHref, label: t("nav.back") }} />
      <div className="flex flex-col items-center gap-4 px-6 py-16 text-center">
        <span className="grid h-14 w-14 place-items-center rounded-lg bg-fill-secondary text-label-secondary" aria-hidden="true">
          <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8">
            <path d="M12 8v5m0 3h.01M4.5 19.5h15L12 4.5z" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </span>
        <h2 className="t-title-3">Interface not built yet</h2>
        <p className="max-w-sm text-callout text-label-secondary">
          The backend for this screen is complete and documented — the interface is not. Rather
          than link you to a dead page, this says so.
        </p>
        {endpoints.length > 0 && (
          <div className="w-full max-w-sm rounded-md bg-fill-quaternary p-3 text-start">
            <p className="pb-1.5 text-caption font-semibold uppercase tracking-wide text-label-secondary">
              Working endpoints
            </p>
            <ul className="flex flex-col gap-1">
              {endpoints.map((endpoint) => (
                <li key={endpoint} className="font-mono text-caption text-label-secondary">
                  {endpoint}
                </li>
              ))}
            </ul>
          </div>
        )}
        {/* The backend's Swagger UI, not a Next.js route — hence a plain anchor. */}
        <a
          href={API_BASE.replace(/\/api\/v1$/, "") + "/docs"}
          target="_blank"
          rel="noreferrer"
          className="text-footnote text-accent-2"
        >
          Try it in the interactive API docs →
        </a>
      </div>
    </>
  );
}
