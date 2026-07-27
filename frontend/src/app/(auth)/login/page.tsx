"use client";

/** Auth: sign in, sign up, OTP verification and the 2FA challenge, in one flow. */

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";

import { Button, Field } from "@/components/ui/primitives";
import { useT } from "@/hooks";
import { ApiError, api } from "@/lib/api";
import { useSession } from "@/store/session";

type Step = "credentials" | "signup" | "verify" | "mfa";

export default function LoginPage() {
  const { t } = useT();
  const router = useRouter();
  const searchParams = useSearchParams();
  const signIn = useSession((state) => state.signIn);
  const completeMfa = useSession((state) => state.completeMfa);

  const [step, setStep] = useState<Step>(searchParams.get("mode") === "signup" ? "signup" : "credentials");
  const [identifier, setIdentifier] = useState("");
  const [password, setPassword] = useState("");
  const [username, setUsername] = useState("");
  const [email, setEmail] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [code, setCode] = useState("");
  const [mfaToken, setMfaToken] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});

  /** Turn an ApiError into either per-field errors or a single banner. */
  const handleError = (caught: unknown) => {
    if (caught instanceof ApiError) {
      const fields = caught.detail.fields as Record<string, string> | undefined;
      if (fields) {
        setFieldErrors(fields);
        setError(null);
        return;
      }
      if (caught.code === "rate_limited") {
        setError(t("state.rateLimitedHint", { seconds: caught.retryAfter ?? 60 }));
        return;
      }
      setError(caught.message);
      return;
    }
    setError(t("state.error"));
  };

  const submit = async (action: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    setFieldErrors({});
    try {
      await action();
    } catch (caught) {
      handleError(caught);
    } finally {
      setBusy(false);
    }
  };

  const onSignIn = () =>
    submit(async () => {
      const result = await signIn(identifier, password);
      if (result.mfaToken) {
        setMfaToken(result.mfaToken);
        setStep("mfa");
        return;
      }
      router.replace("/");
    });

  const onSignUp = () =>
    submit(async () => {
      await api.post("/auth/register", {
        username,
        password,
        email,
        display_name: displayName || undefined,
      });
      setIdentifier(username);
      setStep("verify");
    });

  const onVerify = () =>
    submit(async () => {
      await api.post("/auth/verify", { identifier, code });
      // Verification does not itself authenticate, so sign in straight afterwards.
      const result = await signIn(identifier, password);
      if (result.mfaToken) {
        setMfaToken(result.mfaToken);
        setStep("mfa");
        return;
      }
      router.replace("/");
    });

  const onMfa = () =>
    submit(async () => {
      await completeMfa(mfaToken, code);
      router.replace("/");
    });

  return (
    <div className="mx-auto flex min-h-dvh w-full max-w-sm flex-col justify-center gap-8 px-6 py-12">
      <header className="flex flex-col items-center gap-3 text-center">
        <span className="grid h-16 w-16 place-items-center rounded-xl bg-accent-fill text-accent-on" aria-hidden="true">
          <svg width="32" height="32" viewBox="0 0 24 24" fill="currentColor">
            <path d="M12 2l2.2 6.2L20 10.4l-5.8 2.2L12 19l-2.2-6.4L4 10.4l5.8-2.2z" />
          </svg>
        </span>
        <h1 className="t-title-1">AstraSocial</h1>
      </header>

      {error && (
        // assertive: a failed sign-in must interrupt, or a screen-reader user is left
        // wondering why nothing happened.
        <p role="alert" aria-live="assertive" className="rounded-md bg-red-quiet px-3 py-2 text-center text-footnote text-red-text">
          {error}
        </p>
      )}

      {step === "credentials" && (
        <form
          className="flex flex-col gap-4"
          onSubmit={(event) => {
            event.preventDefault();
            void onSignIn();
          }}
        >
          <Field
            label={t("auth.identifier")}
            value={identifier}
            onChange={(event) => setIdentifier(event.target.value)}
            autoComplete="username"
            autoCapitalize="none"
            required
            error={fieldErrors.identifier}
          />
          <Field
            label={t("auth.password")}
            type="password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            autoComplete="current-password"
            required
            error={fieldErrors.password}
          />
          <Button type="submit" variant="accent" size="lg" loading={busy} fullWidth>
            {t("auth.signIn")}
          </Button>
          <div className="flex items-center justify-between text-footnote">
            <Link href="/reset-password" className="text-accent-2">
              {t("auth.forgot")}
            </Link>
            <button type="button" onClick={() => setStep("signup")} className="text-accent-2">
              {t("auth.signUp")}
            </button>
          </div>
        </form>
      )}

      {step === "signup" && (
        <form
          className="flex flex-col gap-4"
          onSubmit={(event) => {
            event.preventDefault();
            void onSignUp();
          }}
        >
          <Field
            label={t("auth.username")}
            value={username}
            onChange={(event) => setUsername(event.target.value)}
            autoComplete="username"
            autoCapitalize="none"
            required
            error={fieldErrors.username}
          />
          <Field
            label={t("auth.email")}
            type="email"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            autoComplete="email"
            required
            error={fieldErrors.email}
          />
          <Field
            label={t("auth.displayName")}
            value={displayName}
            onChange={(event) => setDisplayName(event.target.value)}
            autoComplete="name"
            error={fieldErrors.display_name}
          />
          <Field
            label={t("auth.password")}
            type="password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            autoComplete="new-password"
            required
            hint="At least 10 characters"
            error={fieldErrors.password}
          />
          <Button type="submit" variant="accent" size="lg" loading={busy} fullWidth>
            {t("auth.signUp")}
          </Button>
          <button type="button" onClick={() => setStep("credentials")} className="text-footnote text-accent-2">
            {t("auth.haveAccount")} {t("auth.signIn")}
          </button>
        </form>
      )}

      {(step === "verify" || step === "mfa") && (
        <form
          className="flex flex-col gap-4"
          onSubmit={(event) => {
            event.preventDefault();
            void (step === "verify" ? onVerify() : onMfa());
          }}
        >
          <div className="flex flex-col gap-1 text-center">
            <h2 className="t-title-3">
              {step === "verify" ? t("auth.verifyTitle") : t("auth.mfaTitle")}
            </h2>
            <p className="text-footnote text-label-secondary">
              {step === "verify"
                ? t("auth.verifyHint", { destination: email || identifier })
                : t("auth.mfaHint")}
            </p>
          </div>
          <Field
            label={step === "verify" ? t("auth.verifyTitle") : t("auth.mfaTitle")}
            value={code}
            onChange={(event) => setCode(event.target.value.replace(/\s/g, ""))}
            // numeric keypad on mobile, and the OS offers the SMS/authenticator code.
            inputMode="numeric"
            autoComplete="one-time-code"
            maxLength={16}
            required
            className="text-center font-mono text-title-3 tracking-[0.3em]"
            error={fieldErrors.code}
          />
          <Button type="submit" variant="accent" size="lg" loading={busy} fullWidth>
            {t("action.confirm")}
          </Button>
          {step === "verify" && (
            <button
              type="button"
              onClick={() =>
                void submit(async () => {
                  await api.post("/auth/resend-otp", { identifier });
                })
              }
              className="text-footnote text-accent-2"
            >
              {t("auth.resend")}
            </button>
          )}
        </form>
      )}
    </div>
  );
}
