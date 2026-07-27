"use client";

/**
 * Close friends.
 *
 * The endpoint is `PUT`, not `POST`/`DELETE` — it replaces the whole list. That shapes the
 * screen: edits are held locally and committed once, so a mis-tap costs nothing until the
 * user saves, and there is no window in which the server holds a half-applied list.
 *
 * Candidates come from the people you follow, because a close friend you do not follow is
 * a contradiction the product does not need to support.
 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";

import { AsyncBoundary, Group, PersonRow, SettingsScreen, StatusLine } from "@/components/settings/Shell";
import { Avatar, Button, EmptyState, Field } from "@/components/ui/primitives";
import { useT } from "@/hooks";
import { ApiError, api } from "@/lib/api";
import { useSession } from "@/store/session";

interface Brief {
  id: string;
  username: string;
  display_name: string;
  avatar_url: string | null;
}

export default function CloseFriendsPage() {
  const { t } = useT();
  const queryClient = useQueryClient();
  const user = useSession((state) => state.user);

  const [selected, setSelected] = useState<Set<string> | null>(null);
  const [filter, setFilter] = useState("");
  const [status, setStatus] = useState<{ tone: "ok" | "error"; text: string } | null>(null);

  const current = useQuery({
    queryKey: ["close-friends"],
    queryFn: () => api.get<Brief[]>("/users/me/close-friends"),
  });

  // Keyed by user *id*, not username — see `/follows/{user_id}/following` in API.md. An
  // earlier version of this screen guessed `/users/{username}/following`, which 404s.
  const following = useQuery({
    queryKey: ["following", user?.id],
    enabled: Boolean(user),
    queryFn: () => api.get<{ items: Brief[] }>(`/follows/${user?.id}/following?limit=100`),
  });

  // Seed the local selection from the server exactly once, when it first arrives.
  useEffect(() => {
    if (current.data && selected === null) {
      setSelected(new Set(current.data.map((friend) => friend.id)));
    }
  }, [current.data, selected]);

  const save = useMutation({
    mutationFn: (userIds: string[]) => api.put("/users/me/close-friends", { user_ids: userIds }),
    onSuccess: () => {
      setStatus({ tone: "ok", text: t("settings.saved") });
      void queryClient.invalidateQueries({ queryKey: ["close-friends"] });
    },
    onError: (error) =>
      setStatus({
        tone: "error",
        text: error instanceof ApiError ? error.message : t("state.error"),
      }),
  });

  const candidates = useMemo(() => {
    const rows = following.data?.items ?? [];
    const needle = filter.trim().toLowerCase();
    if (!needle) return rows;
    return rows.filter(
      (row) =>
        row.username.toLowerCase().includes(needle) ||
        row.display_name.toLowerCase().includes(needle),
    );
  }, [following.data, filter]);

  const chosen = selected ?? new Set<string>();
  const dirty =
    current.data !== undefined &&
    (chosen.size !== current.data.length ||
      current.data.some((friend) => !chosen.has(friend.id)));

  const toggle = (id: string) => {
    const next = new Set(chosen);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setSelected(next);
    setStatus(null);
  };

  return (
    <SettingsScreen title={t("settings.closeFriends")} backLabel={t("settings.title")}>
      <div className="px-4 pt-4">
        <Field
          label={t("settings.filterPeople")}
          value={filter}
          onChange={(event) => setFilter(event.target.value)}
        />
      </div>

      <AsyncBoundary
        isLoading={current.isLoading || following.isLoading}
        error={current.error ?? following.error}
        isEmpty={candidates.length === 0}
        emptyState={
          <EmptyState
            title={t("settings.noCandidates")}
            hint={t("settings.noCandidatesHint")}
          />
        }
      >
        <Group
          title={t("settings.closeFriendsCount", { count: chosen.size })}
          footnote={t("settings.closeFriendsHint")}
        >
          {candidates.map((candidate) => (
            <PersonRow
              key={candidate.id}
              avatar={
                <Avatar src={candidate.avatar_url} name={candidate.display_name} size={40} />
              }
              primary={candidate.display_name}
              secondary={`@${candidate.username}`}
              action={
                <button
                  type="button"
                  role="checkbox"
                  aria-checked={chosen.has(candidate.id)}
                  aria-label={candidate.display_name}
                  onClick={() => toggle(candidate.id)}
                  className={`pressable grid h-7 w-7 shrink-0 place-items-center rounded-full border-2 transition-colors ${
                    chosen.has(candidate.id)
                      ? "border-green bg-green text-white"
                      : "border-separator-strong text-transparent"
                  }`}
                >
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" aria-hidden="true">
                    <path
                      d="M5 13l4 4L19 7"
                      stroke="currentColor"
                      strokeWidth="2.6"
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    />
                  </svg>
                </button>
              }
            />
          ))}
        </Group>
      </AsyncBoundary>

      <div className="px-4">
        <Button
          variant="filled"
          fullWidth
          disabled={!dirty}
          loading={save.isPending}
          onClick={() => save.mutate([...chosen])}
        >
          {t("action.save")}
        </Button>
        {status && <StatusLine tone={status.tone}>{status.text}</StatusLine>}
      </div>
    </SettingsScreen>
  );
}
