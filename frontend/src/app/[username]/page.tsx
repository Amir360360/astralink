"use client";

/** Another user's profile. Private accounts show the shell but gate the grid. */

import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";

import { type PostOut } from "@/components/feed/PostCard";
import { NavigationBar } from "@/components/layout/Chrome";
import { Avatar, Button, EmptyState, SegmentedControl, Spinner } from "@/components/ui/primitives";
import { SmartImage } from "@/components/ui/SmartImage";
import { useInfiniteSentinel, useT } from "@/hooks";
import { api, cursorPaginated } from "@/lib/api";
import { useSession } from "@/store/session";

interface Profile {
  id: string;
  username: string;
  display_name: string;
  avatar_url: string | null;
  cover_url: string | null;
  bio: string;
  pronouns: string | null;
  links: { title: string; url: string }[];
  is_verified: boolean;
  is_private: boolean;
  follower_count: number;
  following_count: number;
  post_count: number;
  is_online: boolean;
  viewer: { following: boolean; follow_requested: boolean; can_view_content: boolean; blocked: boolean };
}

type Tab = "posts" | "reels" | "tagged";

export default function ProfilePage() {
  const params = useParams<{ username: string }>();
  const username = params.username;
  const router = useRouter();
  const { t, compact } = useT();
  const queryClient = useQueryClient();
  const me = useSession((state) => state.user);
  const [tab, setTab] = useState<Tab>("posts");

  const profile = useQuery({
    queryKey: ["profile", username],
    queryFn: () => api.get<Profile>(`/users/${username}`),
  });

  const canView = profile.data?.viewer.can_view_content ?? false;

  const posts = useInfiniteQuery({
    queryKey: ["profile-grid", username, tab],
    ...cursorPaginated<PostOut>(`/users/${username}/${tab}`, { limit: 24 }),
    // Do not even issue the request when content is gated — a 403 in the console is noise.
    enabled: canView,
  });

  const follow = useMutation({
    mutationFn: (next: boolean) =>
      next
        ? api.post(`/follows/${profile.data?.id}`)
        : api.delete(`/follows/${profile.data?.id}`),
    onSuccess: () => void queryClient.invalidateQueries({ queryKey: ["profile", username] }),
  });

  const items = posts.data?.pages.flatMap((page) => page.items) ?? [];
  const sentinelRef = useInfiniteSentinel(
    () => void posts.fetchNextPage(),
    Boolean(posts.hasNextPage) && !posts.isFetchingNextPage,
  );

  if (profile.isLoading) {
    return (
      <>
        <NavigationBar title={username} back={{ href: "/", label: t("nav.back") }} />
        <div className="grid place-items-center py-16"><Spinner /></div>
      </>
    );
  }
  if (!profile.data) {
    return (
      <>
        <NavigationBar title={username} back={{ href: "/", label: t("nav.back") }} />
        <EmptyState title={t("state.notFound")} hint={t("state.notFoundHint")} />
      </>
    );
  }

  const user = profile.data;
  const isMe = me?.id === user.id;
  const followLabel = user.viewer.follow_requested
    ? t("profile.requested")
    : user.viewer.following
      ? t("profile.unfollow")
      : t("profile.follow");

  return (
    <>
      <NavigationBar title={user.username} back={{ href: "/", label: t("nav.back") }} />

      {user.cover_url && (
        <SmartImage src={user.cover_url} alt="" width={1200} height={400} className="w-full" />
      )}

      <header className="flex flex-col gap-4 px-4 py-4">
        <div className="flex items-center gap-6">
          <Avatar src={user.avatar_url} name={user.display_name} size={84} verified={user.is_verified} />
          <dl className="flex flex-1 justify-around text-center">
            <div>
              <dt className="text-caption text-label-secondary">{t("profile.posts")}</dt>
              <dd className="text-callout font-semibold">{compact(user.post_count)}</dd>
            </div>
            <Link href={`/${username}/followers`}>
              <dt className="text-caption text-label-secondary">{t("profile.followers")}</dt>
              <dd className="text-callout font-semibold">{compact(user.follower_count)}</dd>
            </Link>
            <Link href={`/${username}/following`}>
              <dt className="text-caption text-label-secondary">{t("profile.following")}</dt>
              <dd className="text-callout font-semibold">{compact(user.following_count)}</dd>
            </Link>
          </dl>
        </div>

        <div className="flex flex-col gap-0.5">
          <p className="bidi-isolate text-subhead font-semibold">
            {user.display_name}
            {user.pronouns && (
              <span className="ms-2 font-normal text-label-secondary">{user.pronouns}</span>
            )}
          </p>
          {user.bio && <p className="bidi-isolate whitespace-pre-wrap text-subhead">{user.bio}</p>}
          {user.links.map((link) => (
            <a
              key={link.url}
              href={link.url}
              target="_blank"
              rel="noopener noreferrer nofollow"
              className="text-subhead"
            >
              {link.title}
            </a>
          ))}
        </div>

        {!isMe && (
          <div className="flex gap-2">
            <Button
              variant={user.viewer.following ? "filled" : "accent"}
              fullWidth
              loading={follow.isPending}
              onClick={() => follow.mutate(!user.viewer.following)}
            >
              {followLabel}
            </Button>
            <Button
              variant="filled"
              fullWidth
              onClick={() => {
                void api
                  .post<{ id: string }>("/chats/direct", { user_id: user.id })
                  .then((chat) => router.push(`/chats/${chat.id}`))
                  .catch(() => {});
              }}
            >
              {t("profile.message")}
            </Button>
          </div>
        )}
      </header>

      {!canView ? (
        <EmptyState
          title={t("profile.private")}
          hint={t("profile.privateHint")}
          icon={
            <svg width="34" height="34" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
              <rect x="4.5" y="10.5" width="15" height="10" rx="2.5" />
              <path d="M8 10.5V8a4 4 0 0 1 8 0v2.5" strokeLinecap="round" />
            </svg>
          }
        />
      ) : (
        <>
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

          {posts.isLoading ? (
            <div className="grid place-items-center py-12"><Spinner /></div>
          ) : items.length === 0 ? (
            <EmptyState title={t("profile.noPosts")} />
          ) : (
            <div className="explore-grid">
              {items.map((post) => {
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
            {posts.isFetchingNextPage && <Spinner />}
          </div>
        </>
      )}
    </>
  );
}
