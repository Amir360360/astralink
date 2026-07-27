"use client";

/**
 * Chat room: virtualised history, realtime updates, optimistic sending.
 *
 * Two behaviours that separate a working chat from a broken one:
 *
 * **Scroll anchoring.** Loading older messages must not move the viewport. The scroll
 * height is captured before the prepend and restored after, so the message you were
 * reading stays exactly where it was — otherwise the content jumps away every time you
 * scroll up.
 *
 * **Ack reconciliation.** An optimistic row is keyed by `client_id`; when the `ack`
 * arrives it is replaced in place, so the bubble never flickers or duplicates.
 */

import { useInfiniteQuery, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";

import { Bubble, Composer, type MessageOut } from "@/components/chat/Bubble";
import { NavigationBar } from "@/components/layout/Chrome";
import {
  Avatar,
  EmptyState,
  IconButton,
  Spinner,
  TypingDots,
} from "@/components/ui/primitives";
import { useFrame, useT, useTopics, useTypingUsers } from "@/hooks";
import { api, cursorPaginated } from "@/lib/api";
import { realtime, topicFor } from "@/lib/realtime";
import { useSession } from "@/store/session";

interface ChatOut {
  id: string;
  kind: string;
  title: string;
  photo_url: string | null;
  member_count: number;
  is_broadcast: boolean;
  slow_mode_seconds: number;
  self_destruct_seconds: number;
  my_role: string;
  my_permissions: { send_messages: boolean };
  peer: { id: string; username: string; display_name: string; avatar_url: string | null } | null;
  peer_online: boolean;
  peer_last_seen_at: string | null;
  unread_count: number;
}

export default function ChatRoomPage() {
  const params = useParams<{ id: string }>();
  const chatId = params.id;
  const { t, relative } = useT();
  const queryClient = useQueryClient();
  const user = useSession((state) => state.user);

  const scrollRef = useRef<HTMLDivElement>(null);
  const bottomRef = useRef<HTMLDivElement>(null);
  const prependAnchor = useRef<{ height: number; top: number } | null>(null);

  const [optimistic, setOptimistic] = useState<MessageOut[]>([]);
  const [replyTo, setReplyTo] = useState<MessageOut | null>(null);

  useTopics(topicFor.chat(chatId));
  const typingUserIds = useTypingUsers(chatId).filter((id) => id !== user?.id);

  const chat = useQuery({
    queryKey: ["chat", chatId],
    queryFn: () => api.get<ChatOut>(`/chats/${chatId}`),
  });

  const history = useInfiniteQuery({
    queryKey: ["messages", chatId],
    ...cursorPaginated<MessageOut>(`/chats/${chatId}/messages`, { limit: 30 }),
  });

  // The API returns newest-first; the UI reads oldest-first.
  const messages = (history.data?.pages.flatMap((page) => page.items) ?? []).slice().reverse();
  const combined = [...messages, ...optimistic];

  /* ---------------------------------------------------------------- realtime */
  useFrame("ack", (frame) => {
    const correlation = frame.id ?? (frame.d.client_id as string | undefined);
    if (!correlation) return;
    // Drop the optimistic row; the authoritative one arrives via message.new.
    setOptimistic((current) => current.filter((message) => message.client_id !== correlation));
    void queryClient.invalidateQueries({ queryKey: ["messages", chatId] });
  });

  useFrame("message.new", (frame) => {
    if (frame.d.chat_id !== chatId) return;
    void queryClient.invalidateQueries({ queryKey: ["messages", chatId] });
    // Reading a chat you are looking at should not leave it unread.
    if (frame.d.sender_id !== user?.id) {
      realtime.send("message.read", { chat_id: chatId, up_to_seq: frame.d.seq as number });
    }
  });

  useFrame("error", (frame) => {
    // A rejected send must not leave a bubble stuck on "sending" forever.
    if (frame.id) {
      setOptimistic((current) => current.filter((message) => message.client_id !== frame.id));
    }
  });

  /* ---------------------------------------------------------------- scrolling */
  // Capture the anchor *before* the DOM updates with prepended history.
  useEffect(() => {
    if (!history.isFetchingNextPage || !scrollRef.current) return;
    prependAnchor.current = {
      height: scrollRef.current.scrollHeight,
      top: scrollRef.current.scrollTop,
    };
  }, [history.isFetchingNextPage]);

  // Restore it synchronously, before paint, so there is no visible jump.
  useLayoutEffect(() => {
    const node = scrollRef.current;
    const anchor = prependAnchor.current;
    if (!node || !anchor) return;
    node.scrollTop = node.scrollHeight - anchor.height + anchor.top;
    prependAnchor.current = null;
  }, [messages.length]);

  // Stick to the bottom for new messages, but only if the user is already near it —
  // yanking someone back down mid-scroll is hostile.
  useEffect(() => {
    const node = scrollRef.current;
    if (!node) return;
    const nearBottom = node.scrollHeight - node.scrollTop - node.clientHeight < 220;
    if (nearBottom) bottomRef.current?.scrollIntoView({ block: "end" });
  }, [combined.length]);

  useEffect(() => {
    if (chat.data && chat.data.unread_count > 0 && messages.length) {
      const newest = messages[messages.length - 1];
      if (newest) realtime.send("message.read", { chat_id: chatId, up_to_seq: newest.seq });
    }
  }, [chat.data, chatId, messages]);

  const onScroll = useCallback(() => {
    const node = scrollRef.current;
    if (!node || node.scrollTop > 300) return;
    if (history.hasNextPage && !history.isFetchingNextPage) void history.fetchNextPage();
  }, [history]);

  const onReact = useCallback((message: MessageOut, emoji: string) => {
    realtime.send("reaction.toggle", { message_id: message.id, emoji });
  }, []);

  if (!user) return null;

  const detail = chat.data;
  const canSend = detail?.my_permissions?.send_messages ?? true;
  const title = detail?.kind === "direct" ? detail.peer?.display_name ?? "" : detail?.title ?? "";

  const subtitle = detail
    ? detail.kind === "direct"
      ? detail.peer_online
        ? t("chat.online")
        : detail.peer_last_seen_at
          ? t("chat.lastSeen", { when: relative(detail.peer_last_seen_at) })
          : ""
      : detail.kind === "channel"
        ? t("chat.subscribers", { count: detail.member_count })
        : t("chat.members", { count: detail.member_count })
    : "";

  return (
    <div className="flex h-dvh flex-col">
      <NavigationBar
        title={title}
        back={{ href: "/chats", label: t("nav.back") }}
        leading={
          detail && (
            <Link href={detail.kind === "direct" && detail.peer ? `/${detail.peer.username}` : `/chats/${chatId}/info`} className="pressable flex items-center gap-2">
              <Avatar
                src={detail.photo_url ?? detail.peer?.avatar_url}
                name={title || "Chat"}
                size={32}
              />
            </Link>
          )
        }
        trailing={
          <>
            <IconButton label="Voice call">
              <svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" aria-hidden="true">
                <path d="M6.5 3.5h3l1.5 4-2 1.5a11 11 0 0 0 6 6l1.5-2 4 1.5v3a2 2 0 0 1-2 2A16.5 16.5 0 0 1 4.5 5.5a2 2 0 0 1 2-2z" strokeLinejoin="round" />
              </svg>
            </IconButton>
            <IconButton label="Chat info">
              <svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" aria-hidden="true">
                <circle cx="12" cy="12" r="9" />
                <path d="M12 11v5M12 8h.01" strokeLinecap="round" />
              </svg>
            </IconButton>
          </>
        }
      />

      {subtitle && (
        <p className="hairline-b pb-1.5 text-center text-caption text-label-secondary">{subtitle}</p>
      )}

      {detail?.self_destruct_seconds ? (
        <p className="bg-orange-quiet px-4 py-1 text-center text-caption text-orange-text">
          {t("chat.selfDestruct", { seconds: detail.self_destruct_seconds })}
        </p>
      ) : null}

      <div
        ref={scrollRef}
        onScroll={onScroll}
        // overscroll-contain stops a rubber-band at the top of the list from scrolling
        // the page behind it.
        className="flex-1 overflow-y-auto overscroll-contain py-2"
        role="log"
        // polite: new messages are announced without interrupting whatever is being read.
        aria-live="polite"
        aria-label={t("chat.title")}
      >
        {history.isFetchingNextPage && (
          <div className="grid place-items-center py-3">
            <Spinner size={18} />
          </div>
        )}

        {history.isLoading ? (
          <div className="grid place-items-center py-12">
            <Spinner />
          </div>
        ) : combined.length === 0 ? (
          <EmptyState title={t("chat.empty")} hint={t("chat.emptyHint")} />
        ) : (
          combined.map((message, index) => {
            const previous = combined[index - 1];
            const next = combined[index + 1];
            const own = message.sender?.id === user.id;
            const sameSenderAsNext = next?.sender?.id === message.sender?.id;
            const sameSenderAsPrevious = previous?.sender?.id === message.sender?.id;

            return (
              <Bubble
                key={message.id}
                message={message}
                own={own}
                // The tail only appears on the last bubble of a run — a tail on every
                // bubble reads like a comic strip.
                lastOfRun={!sameSenderAsNext}
                showAvatar={!sameSenderAsNext}
                showSender={detail?.kind !== "direct" && !sameSenderAsPrevious}
                onReply={setReplyTo}
                onReact={onReact}
              />
            );
          })
        )}

        {typingUserIds.length > 0 && (
          <div className="px-4 py-1">
            <TypingDots
              label={
                typingUserIds.length === 1
                  ? t("chat.typing")
                  : t("chat.typingMany", { count: typingUserIds.length })
              }
            />
          </div>
        )}

        <div ref={bottomRef} />
      </div>

      <Composer
        chatId={chatId}
        replyTo={replyTo}
        onCancelReply={() => setReplyTo(null)}
        onOptimisticSend={(message) => setOptimistic((current) => [...current, message])}
        disabled={!canSend}
        disabledReason={t("chat.adminOnly")}
        currentUser={{
          id: user.id,
          username: user.username,
          display_name: user.display_name,
          avatar_url: user.avatar_url,
        }}
      />
    </div>
  );
}
