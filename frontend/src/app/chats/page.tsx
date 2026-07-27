"use client";

/** Chat list: pinned first, then by last activity. */

import { useInfiniteQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";

import { NavigationBar } from "@/components/layout/Chrome";
import { Avatar, EmptyState, IconButton, SegmentedControl, SkeletonChatRow, Spinner } from "@/components/ui/primitives";
import { useInfiniteSentinel, useT } from "@/hooks";
import { cursorPaginated } from "@/lib/api";

interface ChatRow {
  id: string;
  kind: string;
  title: string;
  photo_url: string | null;
  unread_count: number;
  unread_mention_count: number;
  is_pinned: boolean;
  is_muted: boolean;
  peer: { username: string; display_name: string; avatar_url: string | null } | null;
  peer_online: boolean;
  draft_text: string;
  last_message: {
    preview: string;
    created_at: string;
    sender: { display_name: string } | null;
    is_service: boolean;
  } | null;
}

export default function ChatListPage() {
  const { t, relative, compact } = useT();
  const [tab, setTab] = useState<"all" | "archived">("all");

  const query = useInfiniteQuery({
    queryKey: ["chats", tab],
    ...cursorPaginated<ChatRow>("/chats", { limit: 30, archived: tab === "archived" }),
  });

  const sentinelRef = useInfiniteSentinel(
    () => void query.fetchNextPage(),
    Boolean(query.hasNextPage) && !query.isFetchingNextPage,
  );

  const chats = query.data?.pages.flatMap((page) => page.items) ?? [];

  return (
    <>
      <NavigationBar
        title={t("chat.title")}
        largeTitle
        trailing={
          <IconButton label={t("chat.new")}>
            <svg width="23" height="23" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" aria-hidden="true">
              <path d="M4 20h16M15.5 4.5l4 4L9 19l-4.5 1 1-4.5z" strokeLinecap="round" strokeLinejoin="round" />
            </svg>
          </IconButton>
        }
      />

      <div className="px-4 pb-2">
        <SegmentedControl
          label={t("chat.title")}
          value={tab}
          onChange={setTab}
          options={[
            { value: "all", label: t("nav.chats") },
            { value: "archived", label: t("chat.archived") },
          ]}
        />
      </div>

      {query.isLoading ? (
        <>
          <SkeletonChatRow />
          <SkeletonChatRow />
          <SkeletonChatRow />
        </>
      ) : chats.length === 0 ? (
        <EmptyState title={t("chat.empty")} hint={t("chat.emptyHint")} />
      ) : (
        <ul>
          {chats.map((chat) => {
            const title = chat.kind === "direct" ? chat.peer?.display_name ?? "" : chat.title;
            // A saved draft is more useful to surface than the last received message —
            // it is the thing you were in the middle of.
            const preview = chat.draft_text
              ? chat.draft_text
              : chat.last_message
                ? chat.kind === "direct" || chat.last_message.is_service
                  ? chat.last_message.preview
                  : `${chat.last_message.sender?.display_name ?? ""}: ${chat.last_message.preview}`
                : "";

            return (
              <li key={chat.id}>
                <Link
                  href={`/chats/${chat.id}`}
                  className="pressable hairline-b flex items-center gap-3 px-4 py-2.5"
                >
                  <span className="relative">
                    <Avatar src={chat.photo_url ?? chat.peer?.avatar_url} name={title || "Chat"} size={54} />
                    {chat.peer_online && (
                      <span
                        className="absolute -bottom-0 -end-0 h-3.5 w-3.5 rounded-full bg-green ring-2 ring-base"
                        aria-label={t("chat.online")}
                      />
                    )}
                  </span>

                  <span className="min-w-0 flex-1">
                    <span className="flex items-center gap-1.5">
                      <span className="bidi-isolate truncate text-callout font-semibold">{title}</span>
                      {chat.is_pinned && (
                        <svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor" className="shrink-0 text-label-tertiary" aria-label={t("chat.pin")}>
                          <path d="M9 3h6l-1 6 4 4v2H6v-2l4-4z" />
                        </svg>
                      )}
                      {chat.is_muted && (
                        <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="shrink-0 text-label-tertiary" aria-label={t("chat.muted")}>
                          <path d="M4 4l16 16M11 5.5v13l-4-3.5H4v-6h3z" strokeLinecap="round" />
                        </svg>
                      )}
                    </span>
                    <span className={`bidi-isolate line-clamp-1 text-subhead ${chat.draft_text ? "text-red-text" : "text-label-secondary"}`}>
                      {chat.draft_text && <span className="me-1">{t("composer.caption")}</span>}
                      {preview}
                    </span>
                  </span>

                  <span className="flex shrink-0 flex-col items-end gap-1">
                    {chat.last_message && (
                      <time dateTime={chat.last_message.created_at} className="text-caption text-label-tertiary">
                        {relative(chat.last_message.created_at)}
                      </time>
                    )}
                    {chat.unread_count > 0 && (
                      <span
                        className={`min-w-[20px] rounded-full px-1.5 text-center text-caption-2 font-semibold ${
                          chat.unread_mention_count > 0
                            ? "bg-accent-fill text-accent-on"
                            : chat.is_muted
                              ? "bg-fill text-label-secondary"
                              : "bg-green text-white"
                        }`}
                      >
                        {compact(chat.unread_count)}
                      </span>
                    )}
                  </span>
                </Link>
              </li>
            );
          })}
        </ul>
      )}

      <div ref={sentinelRef} className="grid place-items-center py-6" aria-hidden="true">
        {query.isFetchingNextPage && <Spinner />}
      </div>
    </>
  );
}
