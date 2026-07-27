"use client";

/**
 * Two-factor authentication.
 *
 * The interesting constraint is that recovery codes are shown exactly once. The server
 * stores only their hashes, so there is no second chance to display them — which means
 * this screen has to make the user acknowledge them before it lets them move on, rather
 * than rendering them in a panel they might scroll past.
 */

import { useState } from "react";

import { Group, SettingsScreen, StatusLine } from "@/components/settings/Shell";
import { Button, Field } from "@/components/ui/primitives";
import { useT } from "@/hooks";
import { ApiError, api } from "@/lib/api";
import { useSession } from "@/store/session";

type Stage = "idle" | "scanning" | "codes" | "disabling";

export default function TwoFactorPage() {
  const { t } = useT();
  const user = useSession((state) => state.user);
  const hydrate = useSession((state) => state.hydrate);

  const [stage, setStage] = useState<Stage>("idle");
  const [secret, setSecret] = useState("");
  const [uri, setUri] = useState("");
  const [code, setCode] = useState("");
  const [password, setPassword] = useState("");
  const [recoveryCodes, setRecoveryCodes] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!user) return null;

  const fail = (caught: unknown) =>
    setError(caught instanceof ApiError ? caught.message : t("state.error"));

  const begin = async () => {
    setBusy(true);
    setError(null);
    try {
      const response = await api.post<{ secret: string; provisioning_uri: string }>(
        "/auth/2fa/setup",
      );
      setSecret(response.secret);
      setUri(response.provisioning_uri);
      setStage("scanning");
    } catch (caught) {
      fail(caught);
    } finally {
      setBusy(false);
    }
  };

  const enable = async () => {
    setBusy(true);
    setError(null);
    try {
      const response = await api.post<{ recovery_codes: string[] }>("/auth/2fa/enable", { code });
      setRecoveryCodes(response.recovery_codes);
      setCode("");
      setStage("codes");
      await hydrate();
    } catch (caught) {
      fail(caught);
    } finally {
      setBusy(false);
    }
  };

  const disable = async () => {
    setBusy(true);
    setError(null);
    try {
      await api.post("/auth/2fa/disable", { password });
      setPassword("");
      setStage("idle");
      await hydrate();
    } catch (caught) {
      fail(caught);
    } finally {
      setBusy(false);
    }
  };

  return (
    <SettingsScreen title={t("settings.twoFactor")} backLabel={t("settings.title")}>
      {/* ---- already on, and not mid-flow ---- */}
      {user.totp_enabled && stage !== "codes" && (
        <Group footnote={t("settings.twoFactorOnHint")}>
          <p className="py-4 text-callout">
            {t("settings.twoFactorOn")}{" "}
            <span className="text-green-text">{t("common.on")}</span>
          </p>
          {stage === "disabling" ? (
            <div className="flex flex-col gap-3 pb-4">
              <Field
                label={t("auth.password")}
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
              />
              <Button
                variant="destructive"
                fullWidth
                loading={busy}
                disabled={!password}
                onClick={() => void disable()}
              >
                {t("settings.twoFactorDisable")}
              </Button>
              <Button variant="plain" fullWidth onClick={() => setStage("idle")}>
                {t("action.cancel")}
              </Button>
            </div>
          ) : (
            <div className="pb-4">
              <Button variant="plain" fullWidth onClick={() => setStage("disabling")}>
                {t("settings.twoFactorDisable")}
              </Button>
            </div>
          )}
        </Group>
      )}

      {/* ---- off ---- */}
      {!user.totp_enabled && stage === "idle" && (
        <Group footnote={t("settings.twoFactorOffHint")}>
          <p className="py-4 text-callout text-label-secondary">{t("settings.twoFactorOff")}</p>
          <div className="pb-4">
            <Button variant="filled" fullWidth loading={busy} onClick={() => void begin()}>
              {t("settings.twoFactorEnable")}
            </Button>
          </div>
        </Group>
      )}

      {/* ---- mid-setup ---- */}
      {stage === "scanning" && (
        <Group title={t("settings.twoFactorStep1")} footnote={t("settings.twoFactorSecretHint")}>
          <div className="flex flex-col gap-3 py-4">
            <p className="text-callout text-label-secondary">{t("settings.twoFactorScan")}</p>
            {/* No QR renderer is bundled: the otpauth:// URI is what authenticators
                actually consume, and a copyable secret works in every app. */}
            <code className="select-all break-all rounded-sm bg-fill-tertiary px-3 py-2 font-mono text-footnote">
              {secret}
            </code>
            <a href={uri} className="text-footnote text-accent-2">
              {t("settings.twoFactorOpenApp")}
            </a>
            <Field
              label={t("settings.twoFactorCode")}
              inputMode="numeric"
              autoComplete="one-time-code"
              maxLength={6}
              value={code}
              onChange={(event) => setCode(event.target.value.replace(/\D/g, ""))}
            />
            <Button
              variant="filled"
              fullWidth
              loading={busy}
              disabled={code.length !== 6}
              onClick={() => void enable()}
            >
              {t("action.confirm")}
            </Button>
            <Button variant="plain" fullWidth onClick={() => setStage("idle")}>
              {t("action.cancel")}
            </Button>
          </div>
        </Group>
      )}

      {/* ---- recovery codes: shown exactly once ---- */}
      {stage === "codes" && (
        <Group title={t("settings.recoveryCodes")} footnote={t("settings.recoveryCodesHint")}>
          <ul className="grid grid-cols-2 gap-2 py-4">
            {recoveryCodes.map((recovery) => (
              <li
                key={recovery}
                className="select-all rounded-sm bg-fill-tertiary px-2 py-1.5 text-center font-mono text-footnote"
              >
                {recovery}
              </li>
            ))}
          </ul>
          <div className="flex flex-col gap-2 pb-4">
            <Button
              variant="tinted"
              fullWidth
              onClick={() => {
                void navigator.clipboard?.writeText(recoveryCodes.join("\n"));
              }}
            >
              {t("action.copy")}
            </Button>
            <Button
              variant="filled"
              fullWidth
              onClick={() => {
                setRecoveryCodes([]);
                setStage("idle");
              }}
            >
              {t("settings.recoveryCodesSaved")}
            </Button>
          </div>
        </Group>
      )}

      {error && (
        <div className="px-4">
          <StatusLine tone="error">{error}</StatusLine>
        </div>
      )}
    </SettingsScreen>
  );
}
