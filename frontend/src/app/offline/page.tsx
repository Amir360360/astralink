/**
 * Offline fallback, precached by the service worker.
 *
 * Deliberately a server component with no data fetching and no client JavaScript — it has to
 * render when there is no network at all, which means it cannot depend on anything except
 * what is already in the cache.
 */
export default function OfflinePage() {
  return (
    <div className="flex min-h-dvh flex-col items-center justify-center gap-4 px-6 text-center">
      <span className="grid h-14 w-14 place-items-center rounded-full bg-fill-secondary text-label-secondary" aria-hidden="true">
        <svg width="26" height="26" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8">
          <path d="M3 3l18 18M8.5 16.5a5 5 0 0 1 7 0M5.5 13a9 9 0 0 1 4-2.3M18.5 13a9 9 0 0 0-3-2M12 20h.01" strokeLinecap="round" />
        </svg>
      </span>
      <h1 className="t-title-2">You&rsquo;re offline</h1>
      <p className="max-w-sm text-callout text-label-secondary">
        Anything you have already viewed is still available. Messages you send will go out as
        soon as you&rsquo;re back.
      </p>
    </div>
  );
}
