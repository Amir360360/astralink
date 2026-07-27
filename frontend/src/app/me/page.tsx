"use client";

/** Own profile: header, tab bar, grid. */

import { useInfiniteQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";

import { type PostOut } from "@/components/feed/PostCard";
import { NavigationBar } from "@/components/layout/Chrome";
import { Avatar, Button, EmptyState, SegmentedControl, Spinner } from "@/components/ui/primitives";
import { SmartImage } from "@/components/ui/SmartImage";
import { useInfiniteSentinel, useT } from "@/hooks";
import { cursorPaginated } from "@/lib/api";
import { useSession } from "@/store/session";

type Tab = "posts" | "reels" | "tagged";

export default function MyProfilePage() {
  const { t, compact } = useT();
  const user = useSession((state) => state.user);
  const [tab, setTab] = useState<Tab>("posts");

  const query = useInfiniteQuery({
    queryKey: ["profile-posts", user?.username, tab],
    ...cursorPaginated<PostOut>(`/users/${user?.username ?? ""}/${tab === "posts" ? "posts" : tab}`, {
      limit: 24,
    }),
    enabled: Boolean(user?.username),
  });

  const posts = query.data?.pages.flatMap((page) => page.items) ?? [];
  const sentinelRef = useInfiniteSentinel(
    () => void query.fetchNextPage(),
    Boolean(query.hasNextPage) && !query.isFetchingNextPage,
  );

  if (!user) return null;

  return (
    <>
      <NavigationBar
        title={user.username}
        trailing={
          <Link href="/settings" aria-label={t("nav.settings")} className="pressable grid h-11 w-11 place-items-center">
            <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" aria-hidden="true">
              <path d="M4 6h16M4 12h16M4 18h16" strokeLinecap="round" />
            </svg>
          </Link>
        }
      />

      <header className="flex flex-col gap-4 px-4 pb-4">
        <div className="flex items-center gap-6">
          <Avatar src={user.avatar_url} name={user.display_name} size={84} verified={user.is_verified} />
          <dl className="flex flex-1 justify-around text-center">
            <div>
              <dt className="text-caption text-label-secondary">{t("profile.posts")}</dt>
              <dd className="text-callout font-semibold">{compact(0)}</dd>
            </div>
            <Link href="/me/followers">
              <dt className="text-caption text-label-secondary">{t("profile.followers")}</dt>
              <dd className="text-callout font-semibold">{compact(0)}</dd>
            </Link>
            <Link href="/me/following">
              <dt className="text-caption text-label-secondary">{t("profile.following")}</dt>
              <dd className="text-callout font-semibold">{compact(0)}</dd>
            </Link>
          </dl>
        </div>

        <div>
          <p className="bidi-isolate text-subhead font-semibold">{user.display_name}</p>
        </div>

        <div className="flex gap-2">
          <Link href="/settings/profile" className="flex-1">
            <Button variant="filled" fullWidth>{t("profile.editProfile")}</Button>
          </Link>
          <Link href="/insights" className="flex-1">
            <Button variant="filled" fullWidth>{t("nav.insights")}</Button>
          </Link>
        </div>
      </header>

      <div className="px-4 pb-3">
        <SegmentedControl
          label={t("nav.profile")}
          value={tab}
          onChange={setTab}
          options={[
            { value: "posts", label: t("profile.posts") },
            { value: "reels", label: t("nav.reels") },
            { value: "tagged", label: t("profile.tagged") },
          ]}
        />
      </div>

      {query.isLoading ? (
        <div className="grid place-items-center py-12"><Spinner /></div>
      ) : posts.length === 0 ? (
        <EmptyState title={t("profile.noPosts")} />
      ) : (
        <div className="explore-grid">
          {posts.map((post) => {
            const media = post.media[0]?.media;
            return (
              <Link key={post.id} href={`/p/${post.id}`} className="pressable">
                <SmartImage
                  src={media?.poster_url ?? media?.url}
                  alt={post.media[0]?.alt_text || post.caption.slice(0, 60) || "Post"}
                  blurhash={media?.blurhash}
                  averageColor={media?.average_color}
                  width={1}
                  height={1}
                />
              </Link>
            );
          })}
        </div>
      )}

      <div ref={sentinelRef} className="grid place-items-center py-8" aria-hidden="true">
        {query.isFetchingNextPage && <Spinner />}
      </div>
    </>
  );
}
