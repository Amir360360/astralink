"use client";

/** Story tray — horizontally scrolling rings, unseen first. */

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";

import { Avatar } from "@/components/ui/primitives";
import { useT } from "@/hooks";
import { api } from "@/lib/api";
import { useSession } from "@/store/session";

interface TrayItem {
  author: { id: string; username: string; display_name: string; avatar_url: string | null };
  story_count: number;
  unseen_count: number;
  has_close_friends_only: boolean;
  latest_at: string;
  preview_blurhash: string | null;
}

export function StoryTray() {
  const { t } = useT();
  const user = useSession((state) => state.user);

  const { data, isLoading } = useQuery({
    queryKey: ["story-tray"],
    queryFn: () => api.get<TrayItem[]>("/stories/tray"),
    // Stories change on the scale of minutes, not seconds.
    staleTime: 60_000,
  });

  if (isLoading) {
    return (
      <div className="hairline-b flex gap-4 overflow-x-auto px-4 py-3" aria-hidden="true">
        {Array.from({ length: 6 }).map((_, index) => (
          <div key={index} className="flex flex-col items-center gap-1.5">
            <div className="skeleton h-16 w-16 rounded-full" />
            <div className="skeleton h-2 w-12" />
          </div>
        ))}
      </div>
    );
  }

  const items = data ?? [];

  return (
    <div
      className="hairline-b no-scrollbar flex gap-4 overflow-x-auto px-4 py-3"
      // A horizontal list of links is a list; naming it lets a screen-reader user skip it.
      role="list"
      aria-label={t("story.highlights")}
      // Snap so a flick lands on a ring rather than half-way between two.
      style={{ scrollSnapType: "x proximity" }}
    >
      {/* Your own story sits first, with a "+" when you have none live. */}
      {user && (
        <Link
          href={items.some((item) => item.author.id === user.id) ? `/stories/user/${user.id}` : "/create/story"}
          role="listitem"
          className="pressable flex w-[68px] shrink-0 flex-col items-center gap-1.5"
          style={{ scrollSnapAlign: "start" }}
        >
          <span className="relative">
            <Avatar src={user.avatar_url} name={user.display_name} size={60} />
            {!items.some((item) => item.author.id === user.id) && (
              <span className="absolute -bottom-0.5 -end-0.5 grid h-5 w-5 place-items-center rounded-full bg-accent-fill text-accent-on ring-2 ring-base">
                <svg width="12" height="12" viewBox="0 0 24 24" aria-hidden="true">
                  <path d="M12 5v14M5 12h14" stroke="currentColor" strokeWidth="3" strokeLinecap="round" />
                </svg>
              </span>
            )}
          </span>
          <span className="w-full truncate text-center text-caption text-label-secondary">
            {t("story.yours")}
          </span>
        </Link>
      )}

      {items
        .filter((item) => item.author.id !== user?.id)
        .map((item) => (
          <Link
            key={item.author.id}
            href={`/stories/user/${item.author.id}`}
            role="listitem"
            className="pressable flex w-[68px] shrink-0 flex-col items-center gap-1.5"
            style={{ scrollSnapAlign: "start" }}
            // The ring colour alone would fail WCAG 1.4.1, so the state is also in the name.
            aria-label={`${item.author.display_name}, ${
              item.unseen_count > 0 ? `${item.unseen_count} unseen` : "all seen"
            }`}
          >
            <Avatar
              src={item.author.avatar_url}
              name={item.author.display_name}
              size={60}
              ring={item.unseen_count > 0 ? "unseen" : "seen"}
            />
            <span className="bidi-isolate w-full truncate text-center text-caption text-label-secondary">
              {item.author.username}
            </span>
          </Link>
        ))}
    </div>
  );
}
