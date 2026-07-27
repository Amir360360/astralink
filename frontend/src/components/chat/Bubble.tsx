"use client";

/**
 * Message bubble and composer.
 *
 * The bubble handles the details that make a chat feel like a chat rather than a list:
 * tails only on the last message of a run, grouped timestamps, and read state shown as
 * a tick pair. Getting runs right matters — a tail on every bubble looks like a
 * comic strip.
 *
 * The composer sends **optimistically** with a `client_id`. The server echoes an `ack`
 * carrying the persisted ID, which replaces the temporary row. Because `client_id` is a
 * server-side idempotency key, a reconnect-and-replay returns the original message
 * instead of double-posting.
 */

import { motion } from "framer-motion";
import { useEffect, useRef, useState } from "react";

import { Avatar, IconButton, Waveform } from "@/components/ui/primitives";
import { RichText, type EntityOut, type MediaOut } from "@/components/feed/PostCard";
import { SmartImage } from "@/components/ui/SmartImage";
import { useChatDraft, useT, useTypingSignal } from "@/hooks";
import { clientId, realtime } from "@/lib/realtime";
import { springDefault } from "@/lib/motion";

export interface MessageOut {
  id: string;
  chat_id: string;
  seq: number;
  kind: string;
  state: string;
  sender: { id: string; username: string; display_name: string; avatar_url: string | null } | null;
  body: string;
  entities: EntityOut[];
  media: MediaOut[];
  reply_to: { id: string; preview: string; sender?: { display_name: string } | null } | null;
  forward: { from_user?: { display_name: string } | null } | null;
  reactions: { emoji: string; count: number; reacted_by_me: boolean }[];
  is_service: boolean;
  is_pinned: boolean;
  read: boolean;
  client_id: string | null;
  created_at: string;
  edited_at: string | null;
  /** Client-only: set on an optimistic row until its ack arrives. */
  pending?: boolean;
}

/* ==================================================================== Bubble */
interface BubbleProps {
  message: MessageOut;
  own: boolean;
  /** True when the next message is from someone else — only then does the tail show. */
  lastOfRun: boolean;
  showAvatar: boolean;
  showSender: boolean;
  onReply: (message: MessageOut) => void;
  onReact: (message: MessageOut, emoji: string) => void;
}

export function Bubble({
  message,
  own,
  lastOfRun,
  showAvatar,
  showSender,
  onReply,
  onReact,
}: BubbleProps) {
  const { t, time } = useT();

  if (message.is_service) {
    return (
      <div className="flex justify-center py-2">
        <span className="material-thin rounded-full px-3 py-1 text-caption text-label-secondary">
          {message.body}
        </span>
      </div>
    );
  }

  if (message.state === "deleted") {
    return (
      <div className={`flex px-3 py-0.5 ${own ? "justify-end" : "justify-start"}`}>
        <span className="rounded-md bg-fill-tertiary px-3 py-2 text-subhead italic text-label-secondary">
          {t("chat.deleted")}
        </span>
      </div>
    );
  }

  return (
    <div className={`flex items-end gap-2 px-3 ${own ? "flex-row-reverse" : "flex-row"} ${lastOfRun ? "pb-2" : "pb-0.5"}`}>
      {/* The avatar slot is always reserved, even when empty, so bubbles in a run stay
          aligned instead of jumping sideways. */}
      <span className="w-7 shrink-0">
        {showAvatar && !own && message.sender && (
          <Avatar src={message.sender.avatar_url} name={message.sender.display_name} size={28} />
        )}
      </span>

      <motion.div
        layout="position"
        transition={springDefault}
        // Swipe toward the centre to reply — the direction mirrors in RTL for free
        // because the constraint is expressed relative to the bubble's own side.
        drag="x"
        dragConstraints={{ left: own ? -60 : 0, right: own ? 0 : 60 }}
        dragElastic={0.2}
        onDragEnd={(_event, info) => {
          if (Math.abs(info.offset.x) > 44) onReply(message);
        }}
        onDoubleClick={() => onReact(message, "❤️")}
        className={[
          "relative max-w-[76%] px-3 py-2",
          own ? "bg-accent-fill text-accent-on" : "bg-fill-tertiary text-label",
          // Asymmetric radii: the corner nearest the tail stays tight, which is what
          // makes a run of bubbles read as one utterance.
          own
            ? lastOfRun
              ? "rounded-[18px] rounded-ee-[6px]"
              : "rounded-[18px] rounded-ee-[6px] rounded-se-[6px]"
            : lastOfRun
              ? "rounded-[18px] rounded-es-[6px]"
              : "rounded-[18px] rounded-es-[6px] rounded-ss-[6px]",
        ].join(" ")}
      >
        {showSender && !own && message.sender && (
          <p className="bidi-isolate mb-0.5 text-caption font-semibold text-accent-2">
            {message.sender.display_name}
          </p>
        )}

        {message.forward?.from_user && (
          <p className="mb-1 text-caption opacity-70">
            {t("chat.forwardedFrom", { name: message.forward.from_user.display_name })}
          </p>
        )}

        {message.reply_to && (
          <div className="mb-1.5 border-s-2 border-current/40 ps-2 opacity-80">
            <p className="text-caption font-medium">
              {message.reply_to.sender?.display_name ?? ""}
            </p>
            <p className="line-clamp-2 text-caption">{message.reply_to.preview}</p>
          </div>
        )}

        {message.media.length > 0 && (
          <div className={`mb-1.5 grid gap-1 ${message.media.length > 1 ? "grid-cols-2" : ""}`}>
            {message.media.map((media) =>
              media.kind === "voice" && media.waveform ? (
                <div key={media.id} className="flex min-w-[180px] items-center gap-2 py-1">
                  <IconButton label="Play">
                    <svg width="20" height="20" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
                      <path d="M8 5.5v13l11-6.5z" />
                    </svg>
                  </IconButton>
                  <Waveform peaks={media.waveform} />
                </div>
              ) : (
                <SmartImage
                  key={media.id}
                  src={media.poster_url ?? media.url}
                  alt={media.alt_text || "Attachment"}
                  blurhash={media.blurhash}
                  averageColor={media.average_color}
                  width={media.width}
                  height={media.height}
                  className="rounded-sm"
                />
              ),
            )}
          </div>
        )}

        {message.body && (
          <p className="bidi-isolate whitespace-pre-wrap break-words text-subhead">
            <RichText text={message.body} entities={message.entities} />
          </p>
        )}

        <span className="mt-0.5 flex items-center justify-end gap-1 text-caption-2 opacity-70">
          {message.edited_at && <span>{t("chat.edited")}</span>}
          <time dateTime={message.created_at}>{time(message.created_at)}</time>
          {own && <DeliveryTicks pending={message.pending} read={message.read} />}
        </span>

        {message.reactions.length > 0 && (
          <div className="absolute -bottom-2.5 flex gap-0.5" style={{ insetInlineEnd: 8 }}>
            {message.reactions.slice(0, 3).map((reaction) => (
              <button
                key={reaction.emoji}
                type="button"
                onClick={() => onReact(message, reaction.emoji)}
                aria-pressed={reaction.reacted_by_me}
                className={`material-thin rounded-full px-1.5 text-caption-2 ${
                  reaction.reacted_by_me ? "text-accent-2" : "text-label-secondary"
                }`}
              >
                {reaction.emoji} {reaction.count}
              </button>
            ))}
          </div>
        )}
      </motion.div>
    </div>
  );
}

/** Sending → single tick → double tick. The universal shorthand, so no label needed. */
function DeliveryTicks({ pending, read }: { pending?: boolean; read: boolean }) {
  if (pending) {
    return (
      <svg width="12" height="12" viewBox="0 0 24 24" aria-label="Sending" role="img">
        <circle cx="12" cy="12" r="8" stroke="currentColor" strokeWidth="2" fill="none" opacity="0.5" />
        <path d="M12 7v5l3 2" stroke="currentColor" strokeWidth="2" strokeLinecap="round" fill="none" />
      </svg>
    );
  }
  return (
    <svg width="15" height="12" viewBox="0 0 20 14" aria-label={read ? "Read" : "Sent"} role="img" fill="none">
      <path d="M1 8l3.5 3.5L11 4" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
      {read && (
        <path d="M8 8l3.5 3.5L18 4" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
      )}
    </svg>
  );
}

/* ==================================================================== Composer */
interface ComposerProps {
  chatId: string;
  replyTo: MessageOut | null;
  onCancelReply: () => void;
  onOptimisticSend: (message: MessageOut) => void;
  disabled?: boolean;
  disabledReason?: string;
  currentUser: { id: string; username: string; display_name: string; avatar_url: string | null };
}

export function Composer({
  chatId,
  replyTo,
  onCancelReply,
  onOptimisticSend,
  disabled,
  disabledReason,
  currentUser,
}: ComposerProps) {
  const { t } = useT();
  const { draft, setDraft, clearDraft } = useChatDraft(chatId);
  const signalTyping = useTypingSignal(chatId);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const [text, setText] = useState(draft);

  // Adopt the cloud draft once it loads, but never clobber something already typed.
  useEffect(() => {
    if (draft && !text) setText(draft);
  }, [draft, text]);

  // Grow to fit, capped at ~6 lines so the composer cannot swallow the conversation.
  useEffect(() => {
    const node = textareaRef.current;
    if (!node) return;
    node.style.height = "auto";
    node.style.height = `${Math.min(node.scrollHeight, 132)}px`;
  }, [text]);

  const send = () => {
    const body = text.trim();
    if (!body || disabled) return;

    const correlation = clientId();

    // Optimistic row. `pending: true` renders the clock tick; the ack replaces it.
    onOptimisticSend({
      id: correlation,
      chat_id: chatId,
      seq: Number.MAX_SAFE_INTEGER,
      kind: "text",
      state: "sending",
      sender: currentUser,
      body,
      entities: [],
      media: [],
      reply_to: replyTo
        ? { id: replyTo.id, preview: replyTo.body.slice(0, 80), sender: replyTo.sender }
        : null,
      forward: null,
      reactions: [],
      is_service: false,
      is_pinned: false,
      read: false,
      client_id: correlation,
      created_at: new Date().toISOString(),
      edited_at: null,
      pending: true,
    });

    realtime.send(
      "message.send",
      {
        chat_id: chatId,
        text: body,
        client_id: correlation,
        ...(replyTo ? { reply_to_id: replyTo.id } : {}),
      },
      correlation,
    );

    setText("");
    clearDraft();
    onCancelReply();
    signalTyping(false);
  };

  if (disabled) {
    return (
      <div className="material-thin px-4 py-3 pb-safe-bottom text-center text-footnote text-label-secondary">
        {disabledReason ?? t("chat.adminOnly")}
      </div>
    );
  }

  return (
    <div className="material-thin sticky bottom-0 pb-safe-bottom">
      {replyTo && (
        <div className="hairline-b flex items-center gap-2 px-4 py-2">
          <div className="min-w-0 flex-1 border-s-2 border-accent-2 ps-2">
            <p className="text-caption font-medium text-accent-2">
              {replyTo.sender?.display_name ?? ""}
            </p>
            <p className="truncate text-caption text-label-secondary">{replyTo.body}</p>
          </div>
          <IconButton label={t("action.cancel")} onClick={onCancelReply}>
            <svg width="18" height="18" viewBox="0 0 24 24" aria-hidden="true">
              <path d="M6 6l12 12M18 6L6 18" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
            </svg>
          </IconButton>
        </div>
      )}

      <div className="flex items-end gap-1 px-2 py-2">
        <IconButton label={t("composer.title")}>
          <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" aria-hidden="true">
            <path d="M12 5v14M5 12h14" strokeLinecap="round" />
          </svg>
        </IconButton>

        <label className="flex-1">
          <span className="visually-hidden">{t("chat.typeMessage")}</span>
          <textarea
            ref={textareaRef}
            value={text}
            rows={1}
            placeholder={t("chat.typeMessage")}
            onChange={(event) => {
              setText(event.target.value);
              setDraft(event.target.value);
              signalTyping(event.target.value.length > 0);
            }}
            onKeyDown={(event) => {
              // Enter sends, Shift+Enter breaks the line — the convention everywhere.
              if (event.key === "Enter" && !event.shiftKey) {
                event.preventDefault();
                send();
              }
            }}
            className="max-h-[132px] w-full resize-none rounded-lg bg-fill-tertiary px-3 py-2 text-subhead outline-none placeholder:text-label-tertiary focus:shadow-[inset_0_0_0_1.5px_var(--accent-1)]"
          />
        </label>

        {text.trim() ? (
          <IconButton label={t("chat.send")} onClick={send} active>
            <svg width="24" height="24" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true" className="flip-rtl">
              <path d="M3.4 20.6 21 12 3.4 3.4l.02 6.9L15 12 3.42 13.7z" />
            </svg>
          </IconButton>
        ) : (
          <IconButton label="Record voice message">
            <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" aria-hidden="true">
              <rect x="9" y="3" width="6" height="11" rx="3" />
              <path d="M5.5 11.5a6.5 6.5 0 0 0 13 0M12 18v3" strokeLinecap="round" />
            </svg>
          </IconButton>
        )}
      </div>
    </div>
  );
}
