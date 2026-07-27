"use client";

/**
 * The small, high-frequency primitives. Grouped in one file because each is a few
 * dozen lines and they are almost always imported together.
 *
 * Every interactive element here: responds on pointer-down, has a ≥44px hit target,
 * carries an accessible name, and shows a focus ring only for keyboard users.
 */

import { motion } from "framer-motion";
import { forwardRef, useEffect, useRef, useState } from "react";

import { springDefault, prefersReducedMotion } from "@/lib/motion";

/* ==================================================================== Button */
type ButtonVariant = "accent" | "filled" | "tinted" | "plain" | "destructive";
type ButtonSize = "sm" | "md" | "lg";

// `bg-accent-fill` rather than `bg-accent`: the decorative gradient is too light to sit
// under white text in dark mode (2.83:1). See the note in tokens.css.
const VARIANT_CLASSES: Record<ButtonVariant, string> = {
  accent: "bg-accent-fill text-accent-on font-semibold",
  filled: "bg-fill text-label font-medium",
  tinted: "bg-accent-quiet text-accent-2 font-medium",
  plain: "text-accent-2 font-medium",
  destructive: "bg-red-text text-white font-semibold",
};

const SIZE_CLASSES: Record<ButtonSize, string> = {
  sm: "h-8 px-3 text-footnote rounded-sm",
  md: "h-11 px-4 text-callout rounded-md",
  lg: "h-13 px-6 text-headline rounded-md",
};

interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
  loading?: boolean;
  fullWidth?: boolean;
}

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant = "filled", size = "md", loading, fullWidth, className = "", children, disabled, ...rest },
  ref,
) {
  return (
    <button
      ref={ref}
      // A loading button stays disabled so a double-tap cannot double-submit.
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      className={[
        "pressable inline-flex items-center justify-center gap-2 transition-colors",
        "disabled:opacity-40 disabled:pointer-events-none",
        VARIANT_CLASSES[variant],
        SIZE_CLASSES[size],
        fullWidth ? "w-full" : "",
        className,
      ].join(" ")}
      {...rest}
    >
      {loading ? <Spinner size={size === "sm" ? 14 : 18} /> : children}
    </button>
  );
});

/* ==================================================================== IconButton */
interface IconButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  /** Required: an icon-only control with no label is invisible to a screen reader. */
  label: string;
  active?: boolean;
}

export const IconButton = forwardRef<HTMLButtonElement, IconButtonProps>(function IconButton(
  { label, active, className = "", children, ...rest },
  ref,
) {
  return (
    <button
      ref={ref}
      type="button"
      aria-label={label}
      aria-pressed={active}
      // grid + fixed 44px is the hit target; the glyph inside can be any size.
      className={[
        "pressable grid h-11 w-11 place-items-center rounded-full",
        active ? "text-accent-2" : "text-label",
        className,
      ].join(" ")}
      {...rest}
    >
      {children}
    </button>
  );
});

/* ==================================================================== Spinner */
export function Spinner({ size = 18, className = "" }: { size?: number; className?: string }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      className={`animate-spin ${className}`}
      role="status"
      aria-label="Loading"
    >
      <circle cx="12" cy="12" r="9" stroke="currentColor" strokeOpacity="0.24" strokeWidth="2.5" />
      <path
        d="M21 12a9 9 0 0 0-9-9"
        stroke="currentColor"
        strokeWidth="2.5"
        strokeLinecap="round"
      />
    </svg>
  );
}

/* ==================================================================== Avatar */
interface AvatarProps {
  src?: string | null;
  name: string;
  size?: number;
  ring?: "none" | "unseen" | "seen";
  verified?: boolean;
}

export function Avatar({ src, name, size = 40, ring = "none", verified }: AvatarProps) {
  const initials = name
    .split(/\s+/)
    .slice(0, 2)
    .map((part) => part[0]?.toUpperCase() ?? "")
    .join("");

  const inner = (
    <span
      className="grid shrink-0 place-items-center overflow-hidden rounded-full bg-fill-secondary text-label-secondary"
      style={{ width: size, height: size, fontSize: size * 0.38 }}
    >
      {src ? (
        <img src={src} alt="" width={size} height={size} className="h-full w-full object-cover" loading="lazy" />
      ) : (
        <span aria-hidden="true">{initials}</span>
      )}
    </span>
  );

  return (
    <span className="relative inline-flex shrink-0">
      {ring === "none" ? (
        inner
      ) : (
        <span className="story-ring inline-flex" data-seen={ring === "seen"}>
          <span className="inline-flex rounded-full bg-base p-[2px]">{inner}</span>
        </span>
      )}
      {verified && (
        <span
          className="absolute -bottom-0.5 -end-0.5 grid place-items-center rounded-full bg-base"
          style={{ width: size * 0.36, height: size * 0.36 }}
        >
          <VerifiedBadge size={size * 0.32} />
        </span>
      )}
    </span>
  );
}

export function VerifiedBadge({ size = 14 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" role="img" aria-label="Verified">
      <path
        d="M12 1.5l2.4 2.1 3.2-.3.9 3.1 2.8 1.6-1.3 2.9 1.3 2.9-2.8 1.6-.9 3.1-3.2-.3L12 22.5l-2.4-2.1-3.2.3-.9-3.1L2.7 16l1.3-2.9L2.7 10.2l2.8-1.6.9-3.1 3.2.3z"
        fill="var(--accent-2)"
      />
      <path d="M8 12.2l2.6 2.6L16 9.4" stroke="#fff" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" fill="none" />
    </svg>
  );
}

/* ==================================================================== Segmented control */
interface SegmentedProps<T extends string> {
  options: { value: T; label: string }[];
  value: T;
  onChange: (value: T) => void;
  label: string;
}

export function SegmentedControl<T extends string>({
  options,
  value,
  onChange,
  label,
}: SegmentedProps<T>) {
  const reduced = prefersReducedMotion();
  const index = Math.max(0, options.findIndex((option) => option.value === value));

  return (
    <div
      role="tablist"
      aria-label={label}
      className="relative flex rounded-sm bg-fill-secondary p-0.5"
      // Roving tabindex: one stop in the tab order, arrows move between segments.
      onKeyDown={(event) => {
        if (event.key !== "ArrowRight" && event.key !== "ArrowLeft") return;
        event.preventDefault();
        const step = event.key === "ArrowRight" ? 1 : -1;
        const next = (index + step + options.length) % options.length;
        onChange(options[next]!.value);
      }}
    >
      <motion.span
        aria-hidden="true"
        className="absolute inset-y-0.5 rounded-[7px] bg-elevated shadow-1"
        style={{ width: `calc(${100 / options.length}% - 2px)` }}
        animate={{ x: `calc(${index * 100}% + ${index * 2}px)` }}
        transition={reduced ? { duration: 0.12 } : springDefault}
      />
      {options.map((option) => (
        <button
          key={option.value}
          role="tab"
          type="button"
          aria-selected={option.value === value}
          tabIndex={option.value === value ? 0 : -1}
          onClick={() => onChange(option.value)}
          className={`relative z-10 flex-1 py-1.5 text-footnote font-medium transition-colors ${
            option.value === value ? "text-label" : "text-label-secondary"
          }`}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}

/* ==================================================================== Toggle */
interface ToggleProps {
  checked: boolean;
  onChange: (checked: boolean) => void;
  label: string;
  description?: string;
  disabled?: boolean;
}

export function Toggle({ checked, onChange, label, description, disabled }: ToggleProps) {
  const reduced = prefersReducedMotion();
  return (
    <label className="flex items-center justify-between gap-4 py-2">
      <span className="min-w-0">
        <span className="block text-callout">{label}</span>
        {description && (
          <span className="mt-0.5 block text-footnote text-label-secondary">{description}</span>
        )}
      </span>
      <button
        type="button"
        role="switch"
        aria-checked={checked}
        aria-label={label}
        disabled={disabled}
        onClick={() => onChange(!checked)}
        className={`pressable relative h-[31px] w-[51px] shrink-0 rounded-full transition-colors disabled:opacity-40 ${
          checked ? "bg-green" : "bg-fill"
        }`}
      >
        <motion.span
          className="absolute top-[2px] h-[27px] w-[27px] rounded-full bg-white shadow-1"
          animate={{ x: checked ? 22 : 2 }}
          transition={reduced ? { duration: 0.12 } : springDefault}
        />
      </button>
    </label>
  );
}

/* ==================================================================== Text field */
interface FieldProps extends React.InputHTMLAttributes<HTMLInputElement> {
  label: string;
  hint?: string;
  error?: string;
}

export const Field = forwardRef<HTMLInputElement, FieldProps>(function Field(
  { label, hint, error, className = "", id, ...rest },
  ref,
) {
  const generated = useRef(`field-${Math.random().toString(36).slice(2, 9)}`);
  const fieldId = id ?? generated.current;
  const describedBy = error ? `${fieldId}-error` : hint ? `${fieldId}-hint` : undefined;

  return (
    <div className="flex flex-col gap-1.5">
      <label htmlFor={fieldId} className="text-footnote font-medium text-label-secondary">
        {label}
      </label>
      <input
        ref={ref}
        id={fieldId}
        aria-invalid={error ? true : undefined}
        aria-describedby={describedBy}
        className={[
          "h-11 rounded-md bg-fill-tertiary px-3 text-body outline-none transition-shadow",
          // Secondary, not tertiary: a placeholder is content the user has to read, and
          // tertiary is only 1.73:1 in light mode.
          "placeholder:text-label-secondary",
          error ? "shadow-[inset_0_0_0_1.5px_var(--red)]" : "focus:shadow-[inset_0_0_0_1.5px_var(--accent-1)]",
          className,
        ].join(" ")}
        {...rest}
      />
      {error ? (
        // assertive: a validation failure needs to interrupt, unlike a passive hint.
        <p id={`${fieldId}-error`} role="alert" className="text-footnote text-red-text">
          {error}
        </p>
      ) : hint ? (
        <p id={`${fieldId}-hint`} className="text-footnote text-label-secondary">
          {hint}
        </p>
      ) : null}
    </div>
  );
});

/* ==================================================================== Typing dots */
export function TypingDots({ label }: { label: string }) {
  const reduced = prefersReducedMotion();
  // Under reduced motion the animated dots become plain text — the information is
  // preserved, the movement is not.
  if (reduced) return <span className="text-footnote text-label-secondary">{label}</span>;

  return (
    <span className="inline-flex items-center gap-1" role="status" aria-label={label}>
      {[0, 1, 2].map((index) => (
        <span
          key={index}
          className="h-1.5 w-1.5 rounded-full bg-label-secondary animate-typing-dot"
          style={{ animationDelay: `${index * 0.16}s` }}
        />
      ))}
    </span>
  );
}

/* ==================================================================== Waveform */
interface WaveformProps {
  peaks: number[];
  progress?: number;
  onSeek?: (fraction: number) => void;
  height?: number;
}

export function Waveform({ peaks, progress = 0, onSeek, height = 28 }: WaveformProps) {
  // Peaks are precomputed server-side, so the bars draw immediately rather than after
  // downloading and decoding the audio.
  return (
    <div
      className="flex cursor-pointer items-end gap-[2px]"
      style={{ height }}
      role={onSeek ? "slider" : undefined}
      aria-label={onSeek ? "Seek" : undefined}
      aria-valuenow={onSeek ? Math.round(progress * 100) : undefined}
      aria-valuemin={onSeek ? 0 : undefined}
      aria-valuemax={onSeek ? 100 : undefined}
      tabIndex={onSeek ? 0 : undefined}
      onClick={(event) => {
        if (!onSeek) return;
        const rect = event.currentTarget.getBoundingClientRect();
        onSeek((event.clientX - rect.left) / rect.width);
      }}
      onKeyDown={(event) => {
        if (!onSeek) return;
        if (event.key === "ArrowRight") onSeek(Math.min(1, progress + 0.05));
        if (event.key === "ArrowLeft") onSeek(Math.max(0, progress - 0.05));
      }}
    >
      {peaks.map((peak, index) => (
        <span
          key={index}
          className="w-[2px] shrink-0 rounded-full transition-colors"
          style={{
            height: `${Math.max(8, peak)}%`,
            background:
              index / peaks.length <= progress ? "var(--accent-2)" : "var(--label-quaternary)",
          }}
        />
      ))}
    </div>
  );
}

/* ==================================================================== Toast */
export interface ToastMessage {
  id: string;
  text: string;
  tone?: "neutral" | "success" | "error";
}

export function Toaster({ toasts, onDismiss }: { toasts: ToastMessage[]; onDismiss: (id: string) => void }) {
  return (
    <div
      className="pointer-events-none fixed inset-x-0 bottom-0 z-toast flex flex-col items-center gap-2 pb-[calc(var(--tab-height)+var(--safe-bottom)+var(--space-4))]"
      // polite: a toast is a status update, not an interruption.
      role="status"
      aria-live="polite"
    >
      {toasts.map((toast) => (
        <motion.div
          key={toast.id}
          layout
          initial={{ opacity: 0, y: 12, scale: 0.96 }}
          animate={{ opacity: 1, y: 0, scale: 1 }}
          exit={{ opacity: 0, scale: 0.96 }}
          transition={springDefault}
          drag="x"
          dragConstraints={{ left: 0, right: 0 }}
          onDragEnd={(_event, info) => {
            if (Math.abs(info.offset.x) > 80) onDismiss(toast.id);
          }}
          className={[
            "material-thick pointer-events-auto max-w-content rounded-md px-4 py-3 text-callout shadow-2",
            toast.tone === "error"
              ? "text-red-text"
              : toast.tone === "success"
                ? "text-green-text"
                : "",
          ].join(" ")}
        >
          {toast.text}
        </motion.div>
      ))}
    </div>
  );
}

/* ==================================================================== Empty state */
export function EmptyState({
  title,
  hint,
  action,
  icon,
}: {
  title: string;
  hint?: string;
  action?: React.ReactNode;
  icon?: React.ReactNode;
}) {
  return (
    <div className="flex flex-col items-center gap-3 px-6 py-16 text-center">
      {icon && <div className="text-label-tertiary">{icon}</div>}
      <h2 className="t-title-3">{title}</h2>
      {hint && <p className="max-w-xs text-callout text-label-secondary">{hint}</p>}
      {action && <div className="mt-2">{action}</div>}
    </div>
  );
}

/* ==================================================================== Skeletons */
export function SkeletonPost() {
  return (
    <article className="py-3" aria-hidden="true">
      <div className="flex items-center gap-3 px-4 pb-3">
        <div className="skeleton h-10 w-10 rounded-full" />
        <div className="flex flex-col gap-1.5">
          <div className="skeleton h-3 w-28" />
          <div className="skeleton h-2.5 w-16" />
        </div>
      </div>
      <div className="skeleton aspect-[4/5] w-full rounded-none" />
      <div className="flex flex-col gap-2 px-4 pt-3">
        <div className="skeleton h-3 w-24" />
        <div className="skeleton h-3 w-3/4" />
      </div>
    </article>
  );
}

export function SkeletonChatRow() {
  return (
    <div className="flex items-center gap-3 px-4 py-3" aria-hidden="true">
      <div className="skeleton h-14 w-14 rounded-full" />
      <div className="flex flex-1 flex-col gap-2">
        <div className="skeleton h-3 w-32" />
        <div className="skeleton h-2.5 w-48" />
      </div>
    </div>
  );
}

/* ==================================================================== Offline banner */
export function OfflineBanner({
  state,
  pending,
  labels,
}: {
  state: "open" | "connecting" | "closed" | "offline";
  pending: number;
  labels: { offline: string; reconnecting: string; pending: string };
}) {
  const [visible, setVisible] = useState(false);

  // Debounce: a 200ms reconnect during a normal page transition should not flash a
  // scary banner. Only a genuinely sustained problem is worth telling people about.
  useEffect(() => {
    if (state === "open") {
      setVisible(false);
      return;
    }
    const timer = window.setTimeout(() => setVisible(true), 1200);
    return () => window.clearTimeout(timer);
  }, [state]);

  if (!visible) return null;

  return (
    <motion.div
      initial={{ y: -40 }}
      animate={{ y: 0 }}
      transition={springDefault}
      role="status"
      aria-live="polite"
      className="material-thin sticky top-0 z-sticky px-4 py-2 text-center text-footnote text-label-secondary"
    >
      {state === "offline" ? labels.offline : labels.reconnecting}
      {pending > 0 && <span className="ms-2">· {labels.pending}</span>}
    </motion.div>
  );
}
