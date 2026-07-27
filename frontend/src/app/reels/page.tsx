"use client";

/**
 * Reels: a full-screen, snap-scrolling vertical feed.
 *
 * The playback rule is the important part: only the item currently in view plays, and
 * everything else is paused. Autoplaying several videos at once destroys battery and
 * bandwidth, and on mobile the browser will start refusing to decode.
 *
 * Videos start muted because every browser blocks autoplay with sound — and because
 * unexpected audio is hostile.
 */

import { useInfiniteQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";

import { type PostOut } from "@/components/feed/PostCard";
import { Avatar, Button, IconButton, Spinner } from "@/components/ui/primitives";
import { SmartImage } from "@/components/ui/SmartImage";
import { useInfiniteSentinel, useT } from "@/hooks";
import { cursorPaginated } from "@/lib/api";

export default function ReelsPage() {
  const [muted, setMuted] = useState(true);

  const query = useInfiniteQuery({
    queryKey: ["reels"],
    ...cursorPaginated<PostOut>("/reels", { limit: 6 }),
  });

  const reels = query.data?.pages.flatMap((page) => page.items) ?? [];
  const sentinelRef = useInfiniteSentinel(
    () => void query.fetchNextPage(),
    Boolean(query.hasNextPage) && !query.isFetchingNextPage,
  );

  return (
    <div className="reel-scroller -mb-[calc(var(--tab-height)+var(--safe-bottom))] bg-black">
      {query.isLoading && (
        <div className="grid h-dvh place-items-center"><Spinner /></div>
      )}

      {reels.map((reel) => (
        <ReelItem key={reel.id} reel={reel} muted={muted} onToggleMute={() => setMuted((m) => !m)} />
      ))}

      <div ref={sentinelRef} className="grid h-24 place-items-center" aria-hidden="true">
        {query.isFetchingNextPage && <Spinner className="text-white" />}
      </div>
    </div>
  );
}

function ReelItem({
  reel,
  muted,
  onToggleMute,
}: {
  reel: PostOut;
  muted: boolean;
  onToggleMute: () => void;
}) {
  const { t, compact } = useT();
  const videoRef = useRef<HTMLVideoElement>(null);
  const itemRef = useRef<HTMLDivElement>(null);
  const [active, setActive] = useState(false);
  const media = reel.media[0]?.media;

  // Play only while at least 60% visible. Anything less and two reels would compete
  // for decode capacity during a scroll.
  useEffect(() => {
    const node = itemRef.current;
    if (!node) return;
    const observer = new IntersectionObserver(
      (entries) => setActive((entries[0]?.intersectionRatio ?? 0) > 0.6),
      { threshold: [0, 0.6, 1] },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const video = videoRef.current;
    if (!video) return;
    if (active) {
      // A rejected play() promise is normal (a policy block), not an error worth logging.
      void video.play().catch(() => {});
    } else {
      video.pause();
      video.currentTime = 0;
    }
  }, [active]);

  return (
    <div ref={itemRef} className="reel-item relative">
      {media?.hls_url || media?.url ? (
        <video
          ref={videoRef}
          src={media.hls_url ?? media.url ?? undefined}
          poster={media.poster_url ?? undefined}
          muted={muted}
          loop
          playsInline
          // metadata, not auto: preloading full video for every off-screen reel would
          // burn a mobile data plan in minutes.
          preload="metadata"
          className="h-full w-full object-cover"
          aria-label={reel.caption || "Reel"}
        />
      ) : (
        <SmartImage
          src={media?.poster_url ?? media?.url}
          alt={reel.caption || "Reel"}
          blurhash={media?.blurhash}
          averageColor={media?.average_color}
          className="h-full w-full"
        />
      )}

      {/* Gradient scrim so white text stays readable over any frame. */}
      <div className="pointer-events-none absolute inset-x-0 bottom-0 h-2/5 bg-gradient-to-t from-black/70 to-transparent" />

      <div className="absolute inset-x-0 bottom-0 flex items-end gap-3 p-4 pb-[calc(var(--tab-height)+var(--safe-bottom)+var(--space-4))]">
        <div className="min-w-0 flex-1 text-white">
          <div className="flex items-center gap-2 pb-2">
            <Link href={`/${reel.author.username}`}>
              <Avatar src={reel.author.avatar_url} name={reel.author.display_name} size={34} />
            </Link>
            <Link href={`/${reel.author.username}`} className="bidi-isolate truncate text-subhead font-semibold">
              {reel.author.username}
            </Link>
            {!reel.viewer.following && (
              <Button size="sm" variant="tinted">{t("profile.follow")}</Button>
            )}
          </div>
          {reel.caption && <p className="line-clamp-2 text-subhead">{reel.caption}</p>}
        </div>

        <div className="flex flex-col items-center gap-3 text-white">
          <ReelAction label={t("post.like")} count={compact(reel.counters.likes)}>
            <svg width="27" height="27" viewBox="0 0 24 24" fill={reel.viewer.liked ? "var(--red)" : "none"} stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
              <path d="M12 20.4s-7.6-4.6-7.6-9.6A4.4 4.4 0 0 1 12 8a4.4 4.4 0 0 1 7.6 2.8c0 5-7.6 9.6-7.6 9.6z" strokeLinecap="round" />
            </svg>
          </ReelAction>
          <ReelAction label={t("post.comment")} count={compact(reel.counters.comments)} href={`/p/${reel.id}`}>
            <svg width="27" height="27" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
              <path d="M21 11.6c0 4.2-4 7.6-9 7.6a10 10 0 0 1-2.6-.34L4.5 21l1.3-3.6A7.1 7.1 0 0 1 3 11.6C3 7.4 7 4 12 4s9 3.4 9 7.6z" strokeLinecap="round" />
            </svg>
          </ReelAction>
          <IconButton label={muted ? "Unmute" : "Mute"} onClick={onToggleMute} className="text-white">
            {muted ? (
              <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
                <path d="M11 5.5v13l-4-3.5H4v-6h3zM16 9l5 6M21 9l-5 6" strokeLinecap="round" />
              </svg>
            ) : (
              <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
                <path d="M11 5.5v13l-4-3.5H4v-6h3zM16 9.5a3.5 3.5 0 0 1 0 5M18.5 7a7 7 0 0 1 0 10" strokeLinecap="round" />
              </svg>
            )}
          </IconButton>
        </div>
      </div>
    </div>
  );
}

function ReelAction({
  label,
  count,
  children,
  href,
}: {
  label: string;
  count: string;
  children: React.ReactNode;
  href?: string;
}) {
  const content = (
    <>
      {children}
      <span className="text-caption-2 font-medium">{count}</span>
    </>
  );
  return href ? (
    <Link href={href} aria-label={label} className="pressable flex flex-col items-center gap-0.5">
      {content}
    </Link>
  ) : (
    <button type="button" aria-label={label} className="pressable flex flex-col items-center gap-0.5">
      {content}
    </button>
  );
}
