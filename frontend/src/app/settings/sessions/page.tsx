"use client";

/**
 * Signed-in devices.
 *
 * The current session is marked and cannot be revoked from here — revoking the session
 * you are using would sign you out with no explanation, so that action lives on the
 * settings screen as an explicit "sign out" instead.
 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";

import { AsyncBoundary, Group, PersonRow, SettingsScreen } from "@/components/settings/Shell";
import { Button, EmptyState } from "@/components/ui/primitives";
import { useT } from "@/hooks";
import { api } from "@/lib/api";
import { useSession } from "@/store/session";

interface DeviceSession {
  id: string;
  device_name: string;
  device_kind: string;
  user_agent: string;
  ip_address: string;
  approx_location: string | null;
  created_at: string;
  last_used_at: string;
  is_current: boolean;
}

export default function SessionsPage() {
  const { t, relative } = useT();
  const router = useRouter();
  const queryClient = useQueryClient();
  const signOut = useSession((state) => state.signOut);

  const query = useQuery({
    queryKey: ["sessions"],
    queryFn: () => api.get<DeviceSession[]>("/auth/sessions"),
  });

  const revoke = useMutation({
    mutationFn: (id: string) => api.delete(`/auth/sessions/${id}`),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["sessions"] }),
  });

  const sessions = query.data ?? [];

  return (
    <SettingsScreen title={t("settings.sessions")} backLabel={t("settings.title")}>
      <AsyncBoundary
        isLoading={query.isLoading}
        error={query.error}
        isEmpty={sessions.length === 0}
        emptyState={<EmptyState title={t("settings.noSessions")} />}
      >
        <Group footnote={t("settings.sessionsHint")}>
          {sessions.map((item) => (
            <PersonRow
              key={item.id}
              avatar={<DeviceGlyph kind={item.device_kind} />}
              primary={
                <>
                  {item.device_name || t("settings.unknownDevice")}
                  {item.is_current && (
                    <span className="ms-2 rounded-full bg-accent-quiet px-2 py-0.5 text-caption text-accent-2">
                      {t("settings.thisDevice")}
                    </span>
                  )}
                </>
              }
              secondary={[
                item.approx_location || item.ip_address,
                relative(item.last_used_at),
              ]
                .filter(Boolean)
                .join(" · ")}
              action={
                item.is_current ? null : (
                  <Button
                    size="sm"
                    variant="plain"
                    loading={revoke.isPending && revoke.variables === item.id}
                    onClick={() => revoke.mutate(item.id)}
                  >
                    {t("settings.revoke")}
                  </Button>
                )
              }
            />
          ))}
        </Group>
      </AsyncBoundary>

      <div className="px-4">
        <Button
          variant="destructive"
          fullWidth
          onClick={() => {
            void api
              .post("/auth/logout-all")
              .then(() => signOut())
              .then(() => router.replace("/"));
          }}
        >
          {t("auth.signOutAll")}
        </Button>
      </div>
    </SettingsScreen>
  );
}

function DeviceGlyph({ kind }: { kind: string }) {
  const isPhone = kind === "ios" || kind === "android" || kind === "mobile";
  return (
    <span
      aria-hidden="true"
      className="grid h-10 w-10 shrink-0 place-items-center rounded-full bg-fill-tertiary text-label-secondary"
    >
      {isPhone ? (
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none">
          <rect x="6" y="2" width="12" height="20" rx="2.5" stroke="currentColor" strokeWidth="1.8" />
          <path d="M10 19h4" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
        </svg>
      ) : (
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none">
          <rect x="2.5" y="4" width="19" height="13" rx="2" stroke="currentColor" strokeWidth="1.8" />
          <path d="M8 20h8" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
        </svg>
      )}
    </span>
  );
}
