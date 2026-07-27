"use client";

import { useEffect } from "react";

/**
 * Route-level error boundary.
 *
 * The message shown is deliberately generic; the `digest` is the only thing that links
 * it to a server log, and leaking an internal error string to a user is both unhelpful
 * and an information disclosure.
 */
export default function ErrorBoundary({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => {
    // In a real deployment this is where Sentry's captureException goes.
    console.error("route error", error.digest);
  }, [error]);

  return (
    <div className="flex min-h-dvh flex-col items-center justify-center gap-4 px-6 text-center">
      <h1 className="t-title-2">Something went wrong</h1>
      <p className="max-w-sm text-callout text-label-secondary">
        We could not load this page. Trying again often helps.
      </p>
      {error.digest && (
        <code className="rounded-sm bg-fill-tertiary px-2 py-1 font-mono text-caption text-label-secondary">
          {error.digest}
        </code>
      )}
      <button
        type="button"
        onClick={reset}
        className="pressable mt-2 rounded-md bg-accent-fill px-5 py-2.5 text-callout font-semibold text-accent-on"
      >
        Try again
      </button>
    </div>
  );
}
