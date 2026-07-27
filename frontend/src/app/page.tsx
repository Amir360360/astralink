"use client";

/** Home feed: story tray, ranked timeline, pull-to-refresh, infinite scroll. */

import { useInfiniteQuery } from "@tanstack/react-query";
import { motion } from "framer-motion";
import { useSearchParams } from "next/navigation";
import Link from "next/link";
import { useState } from "react";

import { StoryTray } from "@/components/feed/StoryTray";
import { PostCard, type PostOut } from "@/components/feed/PostCard";
import { NavigationBar } from "@/components/layout/Chrome";
import {
  Button,
  EmptyState,
  SegmentedControl,
  SkeletonPost,
  Spinner,
} from "@/components/ui/primitives";
import { useInfiniteSentinel, usePullToRefresh, useT } from "@/hooks";
import { cursorPaginated } from "@/lib/api";
import { springDefault } from "@/lib/motion";
import { useSession } from "@/store/session";

type FeedMode = "ranked" | "following";

export default function HomePage() {
  const { t } = useT();
  const user = useSession((state) => state.user);
  const loading = useSession((state) => state.loading);
  const searchParams = useSearchParams();
  const explain = searchParams.get("explain") === "true";
  const [mode, setMode] = useState<FeedMode>("ranked");

  const query = useInfiniteQuery({
    queryKey: ["feed", mode, explain],
    ...cursorPaginated<PostOut>(mode === "ranked" ? "/feed" : "/feed/following", {
      limit: 10,
      ...(explain ? { explain: true } : {}),
    }),
    enabled: Boolean(user),
  });

  const refresher = usePullToRefresh(async () => {
    await query.refetch();
  });

  const sentinelRef = useInfiniteSentinel(
    () => void query.fetchNextPage(),
    Boolean(query.hasNextPage) && !query.isFetchingNextPage,
  );

  if (loading) {
    return (
      <>
        <NavigationBar title={t("feed.title")} />
        <SkeletonPost />
        <SkeletonPost />
      </>
    );
  }

  if (!user) return <SignedOutHero />;

  const posts = query.data?.pages.flatMap((page) => page.items) ?? [];

  return (
    <div {...refresher.handlers} style={{ touchAction: "pan-y" }}>
      <NavigationBar
        title={t("feed.title")}
        trailing={
          <>
            <Link href="/notifications" aria-label={t("nav.notifications")} className="pressable grid h-11 w-11 place-items-center">
              <svg width="23" height="23" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" aria-hidden="true">
                <path d="M12 20.4s-7.6-4.6-7.6-9.6A4.4 4.4 0 0 1 12 8a4.4 4.4 0 0 1 7.6 2.8c0 5-7.6 9.6-7.6 9.6z" strokeLinecap="round" />
              </svg>
            </Link>
            <Link href="/create" aria-label={t("composer.title")} className="pressable grid h-11 w-11 place-items-center">
              <svg width="23" height="23" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" aria-hidden="true">
                <rect x="3.5" y="3.5" width="17" height="17" rx="5" />
                <path d="M12 8.5v7M8.5 12h7" strokeLinecap="round" />
              </svg>
            </Link>
          </>
        }
      />

      {/* Pull-to-refresh spinner: rubber-banded, and it only spins once past the
          threshold so the affordance is discoverable rather than mysterious. */}
      <motion.div
        className="flex items-center justify-center overflow-hidden"
        animate={{ height: refresher.pull }}
        transition={springDefault}
      >
        {refresher.pull > 8 && (
          <span
            className={refresher.ready || refresher.refreshing ? "text-accent-2" : "text-label-tertiary"}
            style={{ transform: `rotate(${refresher.pull * 3}deg)` }}
          >
            <Spinner size={20} className={refresher.refreshing ? "" : "animate-none"} />
          </span>
        )}
      </motion.div>

      <StoryTray />

      <div className="px-4 py-3">
        <SegmentedControl
          label={t("feed.title")}
          value={mode}
          onChange={setMode}
          options={[
            { value: "ranked", label: t("feed.forYou") },
            { value: "following", label: t("feed.following") },
          ]}
        />
      </div>

      {query.isLoading ? (
        <>
          <SkeletonPost />
          <SkeletonPost />
        </>
      ) : posts.length === 0 ? (
        <EmptyState
          title={t("feed.empty")}
          hint={t("feed.emptyHint")}
          action={
            <Link href="/explore">
              <Button variant="accent">{t("nav.explore")}</Button>
            </Link>
          }
        />
      ) : (
        <>
          {posts.map((post) => (
            <PostCard key={post.id} post={post} showExplanation={explain} />
          ))}

          <div ref={sentinelRef} className="grid place-items-center py-8" aria-hidden="true">
            {query.isFetchingNextPage && <Spinner />}
          </div>
        </>
      )}
    </div>
  );
}

function SignedOutHero() {
  const { t } = useT();
  return (
    <div className="flex min-h-dvh flex-col items-center justify-center gap-6 px-6 text-center">
      <div
        className="grid h-20 w-20 place-items-center rounded-xl bg-accent-fill text-accent-on"
        aria-hidden="true"
      >
        <svg width="40" height="40" viewBox="0 0 24 24" fill="currentColor">
          <path d="M12 2l2.2 6.2L20 10.4l-5.8 2.2L12 19l-2.2-6.4L4 10.4l5.8-2.2z" />
        </svg>
      </div>
      <div className="flex flex-col gap-2">
        <h1 className="t-large-title">AstraSocial</h1>
        <p className="max-w-sm text-callout text-label-secondary">
          A ranked media feed and realtime messaging, in one place.
        </p>
      </div>
      <div className="flex w-full max-w-xs flex-col gap-2">
        <Link href="/login" className="w-full">
          <Button variant="accent" size="lg" fullWidth>
            {t("auth.signIn")}
          </Button>
        </Link>
        <Link href="/login?mode=signup" className="w-full">
          <Button variant="plain" size="lg" fullWidth>
            {t("auth.signUp")}
          </Button>
        </Link>
      </div>
    </div>
  );
}
