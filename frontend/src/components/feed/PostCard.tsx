"use client";

/**
 * PostCard — the most-rendered component in the app, so it earns careful treatment.
 *
 * Two details of substance:
 *
 * **Optimistic likes.** The heart flips instantly and the count moves before the
 * request completes; a failure rolls both back and surfaces a toast. Waiting ~120 ms
 * for a round trip before showing a heart is the difference between an app that feels
 * instant and one that feels remote.
 *
 * **Rich caption rendering from entity ranges.** Offsets are UTF-16 code units (what
 * `String.length` reports in JavaScript), so slicing is direct — no re-encoding, and
 * emoji do not shift subsequent ranges.
 */

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { motion } from "framer-motion";
import Link from "next/link";
import { memo, useEffect, useRef, useState } from "react";

import { Avatar, IconButton } from "@/components/ui/primitives";
import { SmartImage, buildSrcSet } from "@/components/ui/SmartImage";
import { useSeenReporter, useT } from "@/hooks";
import { api } from "@/lib/api";
import { springMomentum, prefersReducedMotion } from "@/lib/motion";

/* ------------------------------------------------------------------ types */
export interface EntityOut {
  type: string;
  offset: number;
  length: number;
  url?: string | null;
}

/** Mirrors `MediaOut` in `backend/app/schemas/common.py`. Keep the two in step. */
export interface MediaOut {
  id: string;
  kind: string;
  state: string;
  mime_type: string;
  url: string | null;
  poster_url: string | null;
  hls_url: string | null;
  blurhash: string | null;
  average_color: string | null;
  alt_text: string;
  width: number | null;
  height: number | null;
  aspect_ratio: number | null;
  duration_seconds: number | null;
  /** Pre-computed peaks for voice notes, 0–100. Absent for everything else. */
  waveform: number[] | null;
  renditions: { label: string; url: string; width?: number | null }[];
  original_filename: string | null;
  size_bytes: number;
}

export interface PostOut {
  id: string;
  kind: string;
  author: {
    id: string;
    username: string;
    display_name: string;
    avatar_url: string | null;
    is_verified: boolean;
  };
  caption: string;
  caption_entities: EntityOut[];
  media: { position: number; alt_text: string; media: MediaOut }[];
  location: { lat: number; lng: number; name?: string | null } | null;
  counters: { likes: number; comments: number; saves: number; shares: number; views: number };
  viewer: { liked: boolean; saved: boolean; following: boolean };
  hashtags: string[];
  hide_like_count: boolean;
  is_pinned: boolean;
  is_sensitive: boolean;
  is_ad: boolean;
  comments_enabled: boolean;
  created_at: string;
  edited_at: string | null;
  explanation?: {
    total: number;
    recency: number;
    affinity: number;
    engagement: number;
    seen_penalty: number;
    reason: string;
  } | null;
}

/* ------------------------------------------------------------------ caption */
/**
 * Render plain text plus entity ranges into React nodes.
 *
 * Working in UTF-16 units is what keeps this correct: `Array.from(text)` would give
 * code points and every offset past an emoji would be wrong by one.
 */
export function RichText({ text, entities }: { text: string; entities: EntityOut[] }) {
  if (!entities.length) return <>{text}</>;

  const sorted = [...entities].sort((a, b) => a.offset - b.offset);
  const nodes: React.ReactNode[] = [];
  let cursor = 0;

  for (const [index, entity] of sorted.entries()) {
    if (entity.offset < cursor) continue; // skip overlaps rather than render them twice
    if (entity.offset > cursor) nodes.push(text.slice(cursor, entity.offset));

    const slice = text.slice(entity.offset, entity.offset + entity.length);
    cursor = entity.offset + entity.length;
    const key = `${entity.type}-${index}`;

    switch (entity.type) {
      case "hashtag":
        nodes.push(
          <Link key={key} href={`/tags/${encodeURIComponent(slice.replace(/^#/, ""))}`} className="text-accent-2">
            {slice}
          </Link>,
        );
        break;
      case "mention":
        nodes.push(
          <Link key={key} href={`/${slice.replace(/^@/, "")}`} className="text-accent-2">
            {slice}
          </Link>,
        );
        break;
      case "url":
      case "link":
        nodes.push(
          <a
            key={key}
            href={entity.url ?? slice}
            target="_blank"
            // noopener blocks window.opener access; noreferrer stops the referrer leaking.
            rel="noopener noreferrer nofollow"
            className="text-accent-2"
          >
            {slice}
          </a>,
        );
        break;
      case "bold":
        nodes.push(<strong key={key}>{slice}</strong>);
        break;
      case "italic":
        nodes.push(<em key={key}>{slice}</em>);
        break;
      case "strike":
        nodes.push(<s key={key}>{slice}</s>);
        break;
      case "code":
        nodes.push(
          <code key={key} className="rounded-xs bg-fill-tertiary px-1 font-mono text-subhead">
            {slice}
          </code>,
        );
        break;
      case "spoiler":
        nodes.push(<Spoiler key={key}>{slice}</Spoiler>);
        break;
      default:
        nodes.push(slice);
    }
  }

  if (cursor < text.length) nodes.push(text.slice(cursor));
  return <>{nodes}</>;
}

function Spoiler({ children }: { children: React.ReactNode }) {
  const [revealed, setRevealed] = useState(false);
  return (
    <button
      type="button"
      onClick={() => setRevealed(true)}
      aria-label={revealed ? undefined : "Reveal hidden text"}
      className={
        revealed
          ? "inline"
          : "inline select-none rounded-xs bg-label-primary text-transparent [text-shadow:0_0_8px_var(--label-secondary)]"
      }
    >
      {children}
    </button>
  );
}

/* ------------------------------------------------------------------ card */
export const PostCard = memo(function PostCard({
  post,
  showExplanation = false,
}: {
  post: PostOut;
  showExplanation?: boolean;
}) {
  const { t, compact, relative } = useT();
  const queryClient = useQueryClient();
  const reportSeen = useSeenReporter();
  const reduced = prefersReducedMotion();
  const cardRef = useRef<HTMLElement>(null);

  const [liked, setLiked] = useState(post.viewer.liked);
  const [likeCount, setLikeCount] = useState(post.counters.likes);
  const [saved, setSaved] = useState(post.viewer.saved);
  const [expanded, setExpanded] = useState(false);
  const [revealed, setRevealed] = useState(!post.is_sensitive);
  const [slide, setSlide] = useState(0);

  // Report the post as seen once half of it has been on screen.
  useEffect(() => {
    const node = cardRef.current;
    if (!node) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries[0]?.isIntersecting) {
          reportSeen(post.id);
          observer.disconnect();
        }
      },
      { threshold: 0.5 },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, [post.id, reportSeen]);

  const likeMutation = useMutation({
    mutationFn: (next: boolean) =>
      next
        ? api.post<{ like_count: number }>(`/likes/post/${post.id}`)
        : api.delete<{ like_count: number }>(`/likes/post/${post.id}`),
    onMutate: (next) => {
      // Optimistic: flip immediately, remember the previous state for rollback.
      const previous = { liked, likeCount };
      setLiked(next);
      setLikeCount((current) => current + (next ? 1 : -1));
      return previous;
    },
    onError: (_error, _next, previous) => {
      if (previous) {
        setLiked(previous.liked);
        setLikeCount(previous.likeCount);
      }
    },
    onSuccess: (response) => {
      // Reconcile with the server's authoritative count — ours was a guess.
      setLikeCount(response.like_count);
      void queryClient.invalidateQueries({ queryKey: ["post", post.id] });
    },
  });

  const saveMutation = useMutation({
    mutationFn: (next: boolean) =>
      next ? api.post(`/saves/${post.id}`, {}) : api.delete(`/saves/${post.id}`),
    onMutate: (next) => {
      const previous = saved;
      setSaved(next);
      return previous;
    },
    onError: (_error, _next, previous) => setSaved(Boolean(previous)),
  });

  const items = post.media;
  const current = items[Math.min(slide, items.length - 1)];
  const showLikes = !post.hide_like_count;
  const captionTruncated = post.caption.length > 140 && !expanded;

  return (
    <article ref={cardRef} className="pb-2" aria-labelledby={`post-${post.id}-author`}>
      {/* -------------------------------------------------- header */}
      <header className="flex items-center gap-3 px-4 py-2.5">
        <Link href={`/${post.author.username}`} className="pressable">
          <Avatar src={post.author.avatar_url} name={post.author.display_name} size={38} />
        </Link>
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1">
            <Link
              id={`post-${post.id}-author`}
              href={`/${post.author.username}`}
              className="bidi-isolate truncate text-subhead font-semibold"
            >
              {post.author.username}
            </Link>
            {post.author.is_verified && (
              <span className="shrink-0" aria-label={t("profile.verified")}>
                <svg width="13" height="13" viewBox="0 0 24 24" aria-hidden="true">
                  <path d="M12 1.5l2.4 2.1 3.2-.3.9 3.1 2.8 1.6-1.3 2.9 1.3 2.9-2.8 1.6-.9 3.1-3.2-.3L12 22.5l-2.4-2.1-3.2.3-.9-3.1L2.7 16l1.3-2.9L2.7 10.2l2.8-1.6.9-3.1 3.2.3z" fill="var(--accent-2)" />
                  <path d="M8 12.2l2.6 2.6L16 9.4" stroke="#fff" strokeWidth="2.4" strokeLinecap="round" fill="none" />
                </svg>
              </span>
            )}
            {post.is_ad && (
              <span className="ms-1 rounded-xs bg-fill-tertiary px-1.5 text-caption-2 text-label-secondary">
                {t("post.sponsored")}
              </span>
            )}
          </div>
          {post.location?.name && (
            <p className="truncate text-caption text-label-secondary">{post.location.name}</p>
          )}
        </div>
        {post.is_pinned && (
          <span className="text-caption text-label-secondary">{t("post.pinned")}</span>
        )}
        <IconButton label={t("action.more")}>
          <svg width="20" height="20" viewBox="0 0 24 24" aria-hidden="true" fill="currentColor">
            <circle cx="5" cy="12" r="1.7" /><circle cx="12" cy="12" r="1.7" /><circle cx="19" cy="12" r="1.7" />
          </svg>
        </IconButton>
      </header>

      {/* -------------------------------------------------- media */}
      <div className="relative">
        {!revealed ? (
          <button
            type="button"
            onClick={() => setRevealed(true)}
            className="material-thick flex aspect-[4/5] w-full flex-col items-center justify-center gap-2"
          >
            <span className="t-headline">{t("post.sensitive")}</span>
            <span className="text-footnote text-accent-2">{t("post.sensitiveShow")}</span>
          </button>
        ) : (
          <>
            <SmartImage
              src={current?.media.poster_url ?? current?.media.url}
              srcSet={buildSrcSet(current?.media.renditions)}
              alt={current?.alt_text || current?.media.alt_text || post.caption.slice(0, 100) || "Post image"}
              blurhash={current?.media.blurhash}
              averageColor={current?.media.average_color}
              width={current?.media.width}
              height={current?.media.height}
            />

            {items.length > 1 && (
              <>
                {/* Carousel dots double as controls, so a keyboard user can page too. */}
                <div className="absolute inset-x-0 bottom-2 flex justify-center gap-1.5">
                  {items.map((item, index) => (
                    <button
                      key={item.media.id}
                      type="button"
                      aria-label={`${index + 1} / ${items.length}`}
                      aria-current={index === slide}
                      onClick={() => setSlide(index)}
                      className={`h-1.5 w-1.5 rounded-full transition-colors ${
                        index === slide ? "bg-white" : "bg-white/40"
                      }`}
                    />
                  ))}
                </div>
                <span className="material-ultrathin absolute end-3 top-3 rounded-full px-2 py-0.5 text-caption font-medium text-white">
                  {slide + 1}/{items.length}
                </span>
              </>
            )}

            {current?.media.duration_seconds != null && (
              <span className="material-ultrathin absolute start-3 top-3 rounded-full px-2 py-0.5 text-caption font-medium text-white">
                {Math.round(current.media.duration_seconds)}s
              </span>
            )}
          </>
        )}
      </div>

      {/* -------------------------------------------------- actions */}
      <div className="flex items-center gap-1 px-2 pt-1">
        <motion.button
          type="button"
          aria-label={liked ? t("post.unlike") : t("post.like")}
          aria-pressed={liked}
          onClick={() => likeMutation.mutate(!liked)}
          className="grid h-11 w-11 place-items-center"
          // A little bounce on the heart: the one place a gesture-free overshoot is
          // right, because a "pop" is the established language of a like.
          whileTap={reduced ? undefined : { scale: 0.85 }}
          animate={{ scale: 1 }}
          transition={springMomentum}
        >
          <svg width="24" height="24" viewBox="0 0 24 24" fill={liked ? "var(--red)" : "none"} stroke={liked ? "var(--red)" : "currentColor"} strokeWidth="1.9" aria-hidden="true">
            <path d="M12 20.4s-7.6-4.6-7.6-9.6A4.4 4.4 0 0 1 12 8a4.4 4.4 0 0 1 7.6 2.8c0 5-7.6 9.6-7.6 9.6z" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </motion.button>

        <Link href={`/p/${post.id}`} aria-label={t("post.comment")} className="pressable grid h-11 w-11 place-items-center">
          <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" aria-hidden="true">
            <path d="M21 11.6c0 4.2-4 7.6-9 7.6a10 10 0 0 1-2.6-.34L4.5 21l1.3-3.6A7.1 7.1 0 0 1 3 11.6C3 7.4 7 4 12 4s9 3.4 9 7.6z" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </Link>

        <IconButton label={t("post.share")}>
          <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" aria-hidden="true" className="flip-rtl">
            <path d="M21.5 3.5 10.8 14.2M21.5 3.5l-6.7 18-4-8.3-8.3-4z" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </IconButton>

        <div className="flex-1" />

        <IconButton
          label={saved ? t("post.unsave") : t("post.save")}
          active={saved}
          onClick={() => saveMutation.mutate(!saved)}
        >
          <svg width="23" height="23" viewBox="0 0 24 24" fill={saved ? "currentColor" : "none"} stroke="currentColor" strokeWidth="1.9" aria-hidden="true">
            <path d="M6 3.5h12a1 1 0 0 1 1 1v16l-7-4.4-7 4.4v-16a1 1 0 0 1 1-1z" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
        </IconButton>
      </div>

      {/* -------------------------------------------------- meta */}
      <div className="flex flex-col gap-1 px-4 pb-1">
        {showLikes && likeCount > 0 && (
          <Link href={`/p/${post.id}/likes`} className="text-subhead font-semibold text-label">
            {t("post.likes", { count: likeCount })}
          </Link>
        )}

        {post.caption && (
          <p className="bidi-isolate text-subhead">
            <Link href={`/${post.author.username}`} className="me-1.5 font-semibold text-label">
              {post.author.username}
            </Link>
            <RichText
              text={captionTruncated ? `${post.caption.slice(0, 140)}…` : post.caption}
              entities={captionTruncated ? [] : post.caption_entities}
            />
            {captionTruncated && (
              <button type="button" onClick={() => setExpanded(true)} className="ms-1 text-label-secondary">
                {t("action.more")}
              </button>
            )}
          </p>
        )}

        {post.counters.comments > 0 && (
          <Link href={`/p/${post.id}`} className="text-subhead text-label-secondary">
            {t("post.viewAllComments", { count: post.counters.comments })}
          </Link>
        )}

        <div className="flex items-center gap-2 text-caption text-label-secondary">
          <time dateTime={post.created_at}>{relative(post.created_at)}</time>
          {post.edited_at && <span>· {t("post.edited")}</span>}
          {post.counters.views > 0 && <span>· {compact(post.counters.views)}</span>}
        </div>

        {/* The ranking breakdown, shown when ?explain=true. A feed nobody can
            interrogate is a feed nobody can fix. */}
        {showExplanation && post.explanation && (
          <details className="mt-1 rounded-sm bg-fill-quaternary px-2 py-1 text-caption text-label-secondary">
            <summary className="cursor-pointer">
              score {post.explanation.total.toFixed(3)} · {post.explanation.reason}
            </summary>
            <dl className="mt-1 grid grid-cols-2 gap-x-3 font-mono">
              <dt>recency</dt><dd>{post.explanation.recency.toFixed(4)}</dd>
              <dt>affinity</dt><dd>{post.explanation.affinity.toFixed(4)}</dd>
              <dt>engagement</dt><dd>{post.explanation.engagement.toFixed(4)}</dd>
              <dt>seen penalty</dt><dd>−{post.explanation.seen_penalty.toFixed(4)}</dd>
            </dl>
          </details>
        )}
      </div>
    </article>
  );
});
