"use client";

/** Password reset: request a code, then set a new password. */

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { Button, Field } from "@/components/ui/primitives";
import { useT } from "@/hooks";
import { ApiError, api } from "@/lib/api";

export default function ResetPasswordPage() {
  const { t } = useT();
  const router = useRouter();
  const [step, setStep] = useState<"request" | "confirm">("request");
  const [identifier, setIdentifier] = useState("");
  const [code, setCode] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const run = async (action: () => Promise<void>) => {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : t("state.error"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mx-auto flex min-h-dvh w-full max-w-sm flex-col justify-center gap-6 px-6">
      <h1 className="t-title-2 text-center">{t("auth.forgot")}</h1>

      {error && (
        <p role="alert" className="rounded-md bg-red-quiet px-3 py-2 text-center text-footnote text-red-text">
          {error}
        </p>
      )}
      {notice && (
        <p role="status" className="rounded-md bg-fill-tertiary px-3 py-2 text-center text-footnote text-label-secondary">
          {notice}
        </p>
      )}

      {step === "request" ? (
        <form
          className="flex flex-col gap-4"
          onSubmit={(event) => {
            event.preventDefault();
            void run(async () => {
              await api.post("/auth/password/forgot", { identifier });
              // Deliberately identical whether or not the account exists — a different
              // response here would be an account-enumeration oracle.
              setNotice("If that account exists, a reset code is on its way.");
              setStep("confirm");
            });
          }}
        >
          <Field
            label={t("auth.identifier")}
            value={identifier}
            onChange={(event) => setIdentifier(event.target.value)}
            autoCapitalize="none"
            required
          />
          <Button type="submit" variant="accent" size="lg" loading={busy} fullWidth>
            {t("auth.resend")}
          </Button>
        </form>
      ) : (
        <form
          className="flex flex-col gap-4"
          onSubmit={(event) => {
            event.preventDefault();
            void run(async () => {
              await api.post("/auth/password/reset", {
                identifier,
                code,
                new_password: password,
              });
              router.replace("/login");
            });
          }}
        >
          <Field
            label="Reset code"
            value={code}
            onChange={(event) => setCode(event.target.value.replace(/\s/g, ""))}
            inputMode="numeric"
            autoComplete="one-time-code"
            required
            className="text-center font-mono tracking-[0.3em]"
          />
          <Field
            label={t("auth.password")}
            type="password"
            value={password}
            onChange={(event) => setPassword(event.target.value)}
            autoComplete="new-password"
            required
            hint="At least 10 characters"
          />
          <Button type="submit" variant="accent" size="lg" loading={busy} fullWidth>
            {t("action.confirm")}
          </Button>
        </form>
      )}

      <Link href="/login" className="text-center text-footnote text-accent-2">
        {t("auth.signIn")}
      </Link>
    </div>
  );
}
