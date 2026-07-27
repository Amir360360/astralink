"use client";

/**
 * Notification preferences.
 *
 * The endpoint returns the *effective* preference for every (kind, channel) pair — 22 kinds
 * × 3 channels — including the ones that are only defaults. That is 66 rows, which would be
 * a wall of switches if rendered literally, so this screen groups the kinds into the five
 * categories a person actually thinks in and pivots the channels into columns.
 *
 * Only changed pairs are sent back. The endpoint upserts, so sending all 66 every time would
 * also work, but it would turn every default into a stored row and make future changes to
 * the defaults invisible to existing accounts.
 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { AsyncBoundary, Group, SettingsScreen, StatusLine } from "@/components/settings/Shell";
import { Button, Toggle } from "@/components/ui/primitives";
import { useT } from "@/hooks";
import { ApiError, api } from "@/lib/api";

type Channel = "in_app" | "push" | "email";

interface Preference {
  kind: string;
  channel: Channel;
  enabled: boolean;
}

/** Groups mirror how people describe what they want, not the enum's declaration order. */
const GROUPS: { labelKey: "notifGroup.social" | "notifGroup.content" | "notifGroup.messages" | "notifGroup.money" | "notifGroup.system"; kinds: string[] }[] = [
  {
    labelKey: "notifGroup.social",
    kinds: ["follow", "follow_request", "follow_accepted", "mention", "tag"],
  },
  {
    labelKey: "notifGroup.content",
    kinds: [
      "like",
      "comment",
      "comment_reply",
      "comment_like",
      "story_reaction",
      "story_mention",
      "post_from_following",
      "live_started",
    ],
  },
  {
    labelKey: "notifGroup.messages",
    kinds: ["message", "channel_post", "chat_invite", "join_request", "call_missed"],
  },
  { labelKey: "notifGroup.money", kinds: ["subscription", "tip"] },
  { labelKey: "notifGroup.system", kinds: ["moderation", "announcement"] },
];

const CHANNELS: Channel[] = ["in_app", "push", "email"];

function key(kind: string, channel: Channel) {
  return `${kind}:${channel}`;
}

export default function NotificationSettingsPage() {
  const { t } = useT();
  const queryClient = useQueryClient();

  const [draft, setDraft] = useState<Map<string, boolean> | null>(null);
  const [status, setStatus] = useState<{ tone: "ok" | "error"; text: string } | null>(null);

  const query = useQuery({
    queryKey: ["notification-preferences"],
    queryFn: () => api.get<{ preferences: Preference[] }>("/notifications/preferences"),
  });

  const vapid = useQuery({
    queryKey: ["vapid"],
    queryFn: () => api.get<{ public_key: string; configured: boolean }>(
      "/notifications/push/vapid-key",
    ),
  });

  useEffect(() => {
    if (query.data && draft === null) {
      setDraft(new Map(query.data.preferences.map((p) => [key(p.kind, p.channel), p.enabled])));
    }
  }, [query.data, draft]);

  const save = useMutation({
    mutationFn: (preferences: Preference[]) =>
      api.put("/notifications/preferences", { preferences }),
    onSuccess: () => {
      setStatus({ tone: "ok", text: t("settings.saved") });
      void queryClient.invalidateQueries({ queryKey: ["notification-preferences"] });
    },
    onError: (error) =>
      setStatus({
        tone: "error",
        text: error instanceof ApiError ? error.message : t("state.error"),
      }),
  });

  const server = query.data?.preferences ?? [];
  const changed: Preference[] =
    draft === null
      ? []
      : server
          .filter((p) => draft.get(key(p.kind, p.channel)) !== p.enabled)
          .map((p) => ({ ...p, enabled: draft.get(key(p.kind, p.channel)) ?? p.enabled }));

  const set = (kind: string, channel: Channel, enabled: boolean) => {
    if (draft === null) return;
    const next = new Map(draft);
    next.set(key(kind, channel), enabled);
    setDraft(next);
    setStatus(null);
  };

  return (
    <SettingsScreen title={t("settings.notifications")} backLabel={t("settings.title")}>
      <AsyncBoundary isLoading={query.isLoading || draft === null} error={query.error}>
        {vapid.data && !vapid.data.configured && (
          <div className="px-4 pt-4">
            <p className="rounded-md bg-orange-quiet px-3 py-2 text-footnote text-orange-text">
              {t("settings.pushUnavailable")}
            </p>
          </div>
        )}

        {GROUPS.map((group) => (
          <Group key={group.labelKey} title={t(group.labelKey)}>
            {group.kinds.map((kind) => (
              <fieldset key={kind} className="hairline-b py-3 last:after:hidden">
                <legend className="pb-1.5 text-callout">{t(`notifKind.${kind}` as never)}</legend>
                <div className="flex flex-wrap gap-x-5 gap-y-1">
                  {CHANNELS.map((channel) => {
                    const enabled = draft?.get(key(kind, channel)) ?? false;
                    const unavailable = channel === "push" && vapid.data?.configured === false;
                    return (
                      <label
                        key={channel}
                        className="flex items-center gap-2 text-footnote text-label-secondary"
                      >
                        <input
                          type="checkbox"
                          checked={enabled}
                          disabled={unavailable}
                          onChange={(event) => set(kind, channel, event.target.checked)}
                          className="h-4 w-4 rounded-sm accent-[var(--accent-fill)] disabled:opacity-40"
                        />
                        {t(`notifChannel.${channel}` as never)}
                      </label>
                    );
                  })}
                </div>
              </fieldset>
            ))}
          </Group>
        ))}

        <Group title={t("settings.pushDevice")} footnote={t("settings.pushDeviceHint")}>
          <PushToggle configured={vapid.data?.configured ?? false} publicKey={vapid.data?.public_key ?? ""} />
        </Group>

        <div className="px-4">
          <Button
            variant="filled"
            fullWidth
            disabled={changed.length === 0}
            loading={save.isPending}
            onClick={() => save.mutate(changed)}
          >
            {changed.length === 0
              ? t("action.save")
              : t("settings.saveCount", { count: changed.length })}
          </Button>
          {status && <StatusLine tone={status.tone}>{status.text}</StatusLine>}
        </div>
      </AsyncBoundary>
    </SettingsScreen>
  );
}

/**
 * Per-device push registration.
 *
 * Separate from the per-kind preferences above because it is a browser permission, not a
 * server setting: the same account can be subscribed on a laptop and not on a phone.
 */
function PushToggle({ configured, publicKey }: { configured: boolean; publicKey: string }) {
  const { t } = useT();
  const [subscribed, setSubscribed] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (typeof navigator === "undefined" || !("serviceWorker" in navigator)) {
      setSubscribed(false);
      return;
    }
    void navigator.serviceWorker.ready
      .then((registration) => registration.pushManager.getSubscription())
      .then((existing) => setSubscribed(Boolean(existing)))
      .catch(() => setSubscribed(false));
  }, []);

  const change = async (next: boolean) => {
    setBusy(true);
    try {
      const registration = await navigator.serviceWorker.ready;
      if (next) {
        const subscription = await registration.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: publicKey,
        });
        const json = subscription.toJSON() as { keys?: { p256dh?: string; auth?: string } };
        await api.post("/notifications/push/subscribe", {
          endpoint: subscription.endpoint,
          p256dh: json.keys?.p256dh ?? "",
          auth: json.keys?.auth ?? "",
        });
        setSubscribed(true);
      } else {
        const existing = await registration.pushManager.getSubscription();
        if (existing) {
          await api.delete("/notifications/push/subscribe", {
            endpoint: existing.endpoint,
            p256dh: "",
            auth: "",
          });
          await existing.unsubscribe();
        }
        setSubscribed(false);
      }
    } catch {
      // A refused permission is a normal outcome, not an error worth shouting about.
      setSubscribed(false);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Toggle
      label={t("settings.pushEnable")}
      description={configured ? undefined : t("settings.pushUnavailable")}
      checked={subscribed ?? false}
      disabled={!configured || busy || subscribed === null}
      onChange={(next) => void change(next)}
    />
  );
}
