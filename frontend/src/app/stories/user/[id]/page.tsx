"use client";

/**
 * Stories viewer.
 *
 * The interaction detail that matters: **hold to pause**. The progress bar is a CSS
 * animation driven by `animationPlayState`, so pausing is instant and does not fight React's
 * render cycle. Tapping the left or right third advances — and those thirds mirror in RTL,
 * because "forward" follows reading direction.
 */

import { useQuery } from "@tanstack/react-query";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";

import { Avatar, IconButton, Spinner } from "@/components/ui/primitives";
import { SmartImage } from "@/components/ui/SmartImage";
import { useT } from "@/hooks";
import { api } from "@/lib/api";
import { prefersReducedMotion } from "@/lib/motion";

interface StoryOut {
  id: string;
  author: { id: string; username: string; display_name: string; avatar_url: string | null };
  media: {
    url: string | null;
    poster_url: string | null;
    blurhash: string | null;
    average_color: string | null;
    width: number | null;
    height: number | null;
    kind: string;
  };
  caption: string;
  duration_seconds: number;
  view_count: number;
  created_at: string;
  stickers: { id: string; kind: string; geometry: Record<string, number>; payload: Record<string, unknown> }[];
}

export default function StoriesViewerPage() {
  const params = useParams<{ id: string }>();
  const router = useRouter();
  const { t, relative } = useT();
  const [index, setIndex] = useState(0);
  const [paused, setPaused] = useState(false);
  const reduced = prefersReducedMotion();
  const holdTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  const { data, isLoading } = useQuery({
    queryKey: ["stories", params.id],
    queryFn: () => api.get<StoryOut[]>(`/stories/user/${params.id}`),
  });

  const stories = data ?? [];
  const story = stories[index];

  const advance = useCallback(() => {
    setIndex((current) => {
      if (current + 1 >= stories.length) {
        router.back();
        return current;
      }
      return current + 1;
    });
  }, [router, stories.length]);

  // Register the view, which is what drives the seen state in the tray.
  useEffect(() => {
    if (story) void api.get(`/stories/${story.id}`).catch(() => {});
  }, [story]);

  // Auto-advance. Under reduced motion the timer still runs — the animation is what is
  // suppressed, not the functionality.
  useEffect(() => {
    if (!story || paused) return;
    const timer = window.setTimeout(advance, story.duration_seconds * 1000);
    return () => window.clearTimeout(timer);
  }, [advance, paused, story]);

  if (isLoading) {
    return <div className="grid h-dvh place-items-center bg-black"><Spinner className="text-white" /></div>;
  }
  if (!story) {
    router.back();
    return null;
  }

  return (
    <div
      className="relative h-dvh select-none bg-black"
      // Hold to pause: a 220ms delay distinguishes a hold from a tap, so tapping to advance
      // does not also trigger a pause.
      onPointerDown={() => {
        holdTimer.current = setTimeout(() => setPaused(true), 220);
      }}
      onPointerUp={() => {
        clearTimeout(holdTimer.current);
        setPaused(false);
      }}
      onPointerCancel={() => {
        clearTimeout(holdTimer.current);
        setPaused(false);
      }}
    >
      {/* Progress bars, one per story. */}
      <div className="absolute inset-x-0 top-0 z-20 flex gap-1 px-2 pt-[calc(var(--safe-top)+8px)]">
        {stories.map((item, position) => (
          <div key={item.id} className="h-0.5 flex-1 overflow-hidden rounded-full bg-white/30">
            <div
              className="h-full bg-white"
              style={
                position < index
                  ? { width: "100%" }
                  : position === index
                    ? {
                        width: reduced ? "100%" : "0%",
                        animation: reduced ? undefined : `story-progress ${item.duration_seconds}s linear forwards`,
                        animationPlayState: paused ? "paused" : "running",
                      }
                    : { width: "0%" }
              }
            />
          </div>
        ))}
      </div>

      <header className="absolute inset-x-0 top-0 z-10 flex items-center gap-3 px-4 pt-[calc(var(--safe-top)+20px)]">
        <Avatar src={story.author.avatar_url} name={story.author.display_name} size={34} />
        <div className="min-w-0 flex-1 text-white">
          <p className="bidi-isolate truncate text-subhead font-semibold">{story.author.username}</p>
          <p className="text-caption opacity-80">{relative(story.created_at)}</p>
        </div>
        <IconButton label={t("action.close")} onClick={() => router.back()} className="text-white">
          <svg width="22" height="22" viewBox="0 0 24 24" aria-hidden="true">
            <path d="M6 6l12 12M18 6L6 18" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" />
          </svg>
        </IconButton>
      </header>

      <SmartImage
        src={story.media.poster_url ?? story.media.url}
        alt={story.caption || `Story by ${story.author.display_name}`}
        blurhash={story.media.blurhash}
        averageColor={story.media.average_color}
        width={story.media.width}
        height={story.media.height}
        className="h-full w-full"
        priority
      />

      {/* Interactive stickers, positioned in normalised coordinates so they land in the same
          place relative to the media at any screen size. */}
      {story.stickers.map((sticker) => (
        <div
          key={sticker.id}
          className="material-thin absolute z-10 rounded-md px-3 py-2 text-center text-subhead"
          style={{
            insetInlineStart: `${(sticker.geometry.x ?? 0.5) * 100}%`,
            top: `${(sticker.geometry.y ?? 0.5) * 100}%`,
            width: `${(sticker.geometry.w ?? 0.6) * 100}%`,
            transform: `translate(-50%, -50%) rotate(${sticker.geometry.rotation ?? 0}deg)`,
          }}
        >
          {String(sticker.payload.question ?? sticker.kind)}
        </div>
      ))}

      {story.caption && (
        <p className="absolute inset-x-0 bottom-24 z-10 px-6 text-center text-body text-white drop-shadow">
          {story.caption}
        </p>
      )}

      {/* Tap zones. Ordered by reading direction, so RTL gets them the right way round. */}
      <button
        type="button"
        aria-label="Previous story"
        onClick={() => setIndex((current) => Math.max(0, current - 1))}
        className="absolute inset-y-0 start-0 z-10 w-1/3"
      />
      <button
        type="button"
        aria-label="Next story"
        onClick={advance}
        className="absolute inset-y-0 end-0 z-10 w-1/3"
      />

      <style>{`@keyframes story-progress { from { width: 0% } to { width: 100% } }`}</style>
    </div>
  );
}
