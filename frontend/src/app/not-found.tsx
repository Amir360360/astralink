import Link from "next/link";

export default function NotFound() {
  return (
    <div className="flex min-h-dvh flex-col items-center justify-center gap-4 px-6 text-center">
      <span className="t-large-title text-label-tertiary" aria-hidden="true">404</span>
      <h1 className="t-title-2">Page not found</h1>
      <p className="max-w-sm text-callout text-label-secondary">
        That link may be broken, or the page may have been removed.
      </p>
      <Link
        href="/"
        className="pressable mt-2 rounded-md bg-accent-fill px-5 py-2.5 text-callout font-semibold text-accent-on"
      >
        Go home
      </Link>
    </div>
  );
}
