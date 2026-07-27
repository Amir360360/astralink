"use client";

/** Settings: appearance, language, accent, privacy and security. */

import Link from "next/link";
import { useRouter } from "next/navigation";

import { NavigationBar } from "@/components/layout/Chrome";
import { Button, SegmentedControl, Toggle } from "@/components/ui/primitives";
import { useT } from "@/hooks";
import { api } from "@/lib/api";
import { useSession } from "@/store/session";

// Evenly spaced hues. In OKLCH every one of these lands on the same chroma and
// lightness, so no choice can produce unreadable text on the accent.
const ACCENT_HUES = [211, 250, 285, 320, 12, 40, 145, 190];

export default function SettingsPage() {
  const { t } = useT();
  const router = useRouter();
  const user = useSession((state) => state.user);
  const theme = useSession((state) => state.theme);
  const locale = useSession((state) => state.locale);
  const accentHue = useSession((state) => state.accentHue);
  const setTheme = useSession((state) => state.setTheme);
  const setLocale = useSession((state) => state.setLocale);
  const setAccentHue = useSession((state) => state.setAccentHue);
  const patchProfile = useSession((state) => state.patchProfile);
  const signOut = useSession((state) => state.signOut);

  if (!user) return null;

  // Fire-and-forget, but through the store so the toggle reflects what the server
  // actually kept rather than what we optimistically assumed.
  const patch = (body: Record<string, unknown>) => {
    void patchProfile(body).catch(() => {});
  };

  return (
    <>
      <NavigationBar title={t("settings.title")} largeTitle />

      <Section title={t("settings.account")}>
        <Row href="/settings/profile" label={t("settings.editProfile")} value={`@${user.username}`} />
      </Section>

      <Section title={t("settings.appearance")}>
        <div className="py-2">
          <SegmentedControl
            label={t("settings.theme")}
            value={theme}
            onChange={setTheme}
            options={[
              { value: "system", label: t("settings.themeSystem") },
              { value: "light", label: t("settings.themeLight") },
              { value: "dark", label: t("settings.themeDark") },
            ]}
          />
        </div>

        <fieldset className="py-2">
          <legend className="pb-2 text-footnote font-medium text-label-secondary">
            {t("settings.accentColour")}
          </legend>
          <div className="flex gap-3">
            {ACCENT_HUES.map((hue) => (
              <button
                key={hue}
                type="button"
                aria-label={`Hue ${hue}`}
                aria-pressed={hue === accentHue}
                onClick={() => setAccentHue(hue)}
                className={`pressable h-9 w-9 rounded-full transition-shadow ${
                  hue === accentHue ? "ring-2 ring-label ring-offset-2 ring-offset-base" : ""
                }`}
                style={{
                  background: `linear-gradient(135deg, oklch(0.68 0.19 ${hue - 12}), oklch(0.62 0.23 ${hue + 44}))`,
                }}
              />
            ))}
          </div>
        </fieldset>

        <div className="py-2">
          <SegmentedControl
            label={t("settings.language")}
            value={locale}
            onChange={setLocale}
            options={[
              { value: "en", label: "English" },
              { value: "fa", label: "فارسی" },
            ]}
          />
        </div>
      </Section>

      <Section title={t("settings.privacy")}>
        <Toggle
          label={t("settings.privateAccount")}
          description={t("settings.privateAccountHint")}
          checked={user.is_private}
          onChange={(next) => patch({ is_private: next })}
        />
        <Toggle
          label={t("settings.activityStatus")}
          checked={user.presence_privacy !== "nobody"}
          onChange={(next) => patch({ presence_privacy: next ? "everyone" : "nobody" })}
        />
        <Toggle
          label={t("settings.readReceipts")}
          checked={user.read_receipts_enabled}
          onChange={(next) => patch({ read_receipts_enabled: next })}
        />
        <Toggle
          label={t("settings.messageRequests")}
          checked={user.allow_message_requests}
          onChange={(next) => patch({ allow_message_requests: next })}
        />
        <Toggle
          label={t("settings.hideLikes")}
          checked={user.hide_like_counts}
          onChange={(next) => patch({ hide_like_counts: next })}
        />
        <Row href="/settings/blocked" label={t("settings.blocked")} />
        <Row href="/settings/muted" label={t("settings.muted")} />
        <Row href="/settings/close-friends" label={t("settings.closeFriends")} />
      </Section>

      <Section title={t("settings.security")}>
        <Row
          href="/settings/2fa"
          label={t("settings.twoFactor")}
          value={user.totp_enabled ? t("common.on") : t("common.off")}
        />
        <Row href="/settings/sessions" label={t("settings.sessions")} />
        <Row href="/settings/notifications" label={t("settings.notifications")} />
      </Section>

      <Section title={t("settings.account")}>
        <Row href="/settings/export" label={t("settings.dataExport")} />
        {user.is_staff && <Row href="/admin" label="Admin dashboard" />}
        <div className="flex flex-col gap-2 py-3">
          <Button
            variant="filled"
            fullWidth
            onClick={() => {
              void signOut().then(() => router.replace("/"));
            }}
          >
            {t("auth.signOut")}
          </Button>
          <Button
            variant="plain"
            fullWidth
            onClick={() => {
              void api.post("/auth/logout-all").then(() => signOut()).then(() => router.replace("/"));
            }}
          >
            {t("auth.signOutAll")}
          </Button>
        </div>
      </Section>
    </>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="px-4 pb-6">
      <h2 className="pb-1 pt-4 text-footnote font-semibold uppercase tracking-wide text-label-secondary">
        {title}
      </h2>
      <div className="rounded-md bg-elevated px-4">{children}</div>
    </section>
  );
}

function Row({ href, label, value }: { href: string; label: string; value?: string }) {
  return (
    <Link href={href} className="pressable hairline-b flex items-center justify-between gap-3 py-3 last:after:hidden">
      <span className="text-callout">{label}</span>
      <span className="ms-auto truncate text-callout text-label-secondary">{value}</span>
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" className="flip-rtl text-label-tertiary" aria-hidden="true">
        <path d="M9 5l7 7-7 7" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
    </Link>
  );
}
