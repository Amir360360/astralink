"use client";

/** Notification centre — batched server-side, so "Ali and 47 others" is one row. */

import { useInfiniteQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";

import { NavigationBar } from "@/components/layout/Chrome";
import { Avatar, Button, EmptyState, Spinner } from "@/components/ui/primitives";
import { useInfiniteSentinel, useT } from "@/hooks";
import { api, cursorPaginated } from "@/lib/api";

interface NotificationRow {
  id: string;
  kind: string;
  actors: { id: string; username: string; display_name: string; avatar_url: string | null }[];
  actor_count: number;
  body: string;
  target_preview: { blurhash: string | null; thumbnail_url: string } | null;
  deep_link: string | null;
  read: boolean;
  created_at: string;
}

export default function NotificationsPage() {
  const { t, relative } = useT();
  const queryClient = useQueryClient();

  const query = useInfiniteQuery({
    queryKey: ["notifications"],
    ...cursorPaginated<NotificationRow>("/notifications", { limit: 25 }),
  });

  const markRead = useMutation({
    mutationFn: () => api.post("/notifications/read", { notification_ids: null }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["notifications"] });
      void queryClient.invalidateQueries({ queryKey: ["unread-notifications"] });
    },
  });

  const items = query.data?.pages.flatMap((page) => page.items) ?? [];
  const sentinelRef = useInfiniteSentinel(
    () => void query.fetchNextPage(),
    Boolean(query.hasNextPage) && !query.isFetchingNextPage,
  );

  return (
    <>
      <NavigationBar
        title={t("notif.title")}
        largeTitle
        trailing={
          items.some((item) => !item.read) ? (
            <Button size="sm" variant="plain" onClick={() => markRead.mutate()} loading={markRead.isPending}>
              {t("notif.markAllRead")}
            </Button>
          ) : null
        }
      />

      {query.isLoading ? (
        <div className="grid place-items-center py-12"><Spinner /></div>
      ) : items.length === 0 ? (
        <EmptyState title={t("notif.empty")} />
      ) : (
        <ul>
          {items.map((item) => {
            const primary = item.actors[0];
            const label =
              item.actor_count > 1 && primary
                ? t("notif.andOthers", { name: primary.username, count: item.actor_count - 1 })
                : primary?.username ?? "";

            return (
              <li key={item.id}>
                <Link
                  href={item.deep_link ?? "/"}
                  className={`pressable hairline-b flex items-center gap-3 px-4 py-3 ${
                    item.read ? "" : "bg-accent-quiet"
                  }`}
                >
                  {/* Stacked avatars for a batch: shows at a glance that several people
                      did the same thing. */}
                  <span className="flex shrink-0">
                    {item.actors.slice(0, 3).map((actor, index) => (
                      <span key={actor.id} style={{ marginInlineStart: index === 0 ? 0 : -14 }}>
                        <Avatar src={actor.avatar_url} name={actor.display_name} size={42} />
                      </span>
                    ))}
                  </span>

                  <span className="min-w-0 flex-1 text-subhead">
                    <span className="bidi-isolate font-semibold">{label}</span>{" "}
                    <span className="text-label-secondary">{item.body}</span>{" "}
                    <time dateTime={item.created_at} className="text-caption text-label-tertiary">
                      {relative(item.created_at)}
                    </time>
                  </span>

                  {item.target_preview?.thumbnail_url && (
                    <img
                      src={item.target_preview.thumbnail_url}
                      alt=""
                      width={44}
                      height={44}
                      className="h-11 w-11 shrink-0 rounded-xs object-cover"
                      loading="lazy"
                    />
                  )}
                </Link>
              </li>
            );
          })}
        </ul>
      )}

      <div ref={sentinelRef} className="grid place-items-center py-8" aria-hidden="true">
        {query.isFetchingNextPage && <Spinner />}
      </div>
    </>
  );
}
