"use client";

/** Explore: search, trending hashtags, suggested accounts, personalised grid. */

import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useState } from "react";

import { NavigationBar } from "@/components/layout/Chrome";
import { Avatar, Button, EmptyState, Field, Spinner } from "@/components/ui/primitives";
import { SmartImage } from "@/components/ui/SmartImage";
import { type PostOut } from "@/components/feed/PostCard";
import { useInfiniteSentinel, useT } from "@/hooks";
import { api, cursorPaginated } from "@/lib/api";

interface Trending { tag: string; post_count: number; velocity: number; sample_blurhashes: string[] }
interface Suggested {
  user: { id: string; username: string; display_name: string; avatar_url: string | null; is_verified: boolean };
  reason: string;
  mutual_count: number;
}

export default function ExplorePage() {
  const { t, compact } = useT();
  const [term, setTerm] = useState("");

  const trending = useQuery({
    queryKey: ["trending"],
    queryFn: () => api.get<Trending[]>("/explore/trending", { query: { limit: 10 } }),
    staleTime: 5 * 60_000,
  });

  const suggested = useQuery({
    queryKey: ["suggested"],
    queryFn: () => api.get<Suggested[]>("/explore/suggested-users", { query: { limit: 8 } }),
    staleTime: 10 * 60_000,
  });

  const grid = useInfiniteQuery({
    queryKey: ["explore"],
    ...cursorPaginated<PostOut>("/explore", { limit: 24 }),
  });

  const search = useQuery({
    queryKey: ["search", term],
    queryFn: () =>
      api.get<{ users: Suggested["user"][]; hashtags: Trending[]; engine: string }>("/search", {
        query: { q: term, types: "user,hashtag" },
      }),
    // Only search once the term is long enough to be meaningful — a request per
    // keystroke from the first letter is mostly wasted work.
    enabled: term.trim().length >= 2,
  });

  const posts = grid.data?.pages.flatMap((page) => page.items) ?? [];
  const sentinelRef = useInfiniteSentinel(
    () => void grid.fetchNextPage(),
    Boolean(grid.hasNextPage) && !grid.isFetchingNextPage,
  );

  return (
    <>
      <NavigationBar title={t("nav.explore")} />

      <div className="px-4 pb-3">
        <Field
          label={t("search.placeholder")}
          type="search"
          value={term}
          onChange={(event) => setTerm(event.target.value)}
          placeholder={t("search.placeholder")}
          autoCapitalize="none"
        />
      </div>

      {term.trim().length >= 2 ? (
        <section className="px-4">
          {search.isLoading ? (
            <div className="grid place-items-center py-8"><Spinner /></div>
          ) : (search.data?.users.length ?? 0) + (search.data?.hashtags.length ?? 0) === 0 ? (
            <EmptyState title={t("search.noResults", { query: term })} />
          ) : (
            <>
              {search.data?.users.length ? (
                <>
                  <h2 className="pb-2 pt-1 text-footnote font-semibold text-label-secondary">{t("search.people")}</h2>
                  <ul className="flex flex-col">
                    {search.data.users.map((person) => (
                      <li key={person.id}>
                        <Link href={`/${person.username}`} className="pressable flex items-center gap-3 py-2">
                          <Avatar src={person.avatar_url} name={person.display_name} size={44} verified={person.is_verified} />
                          <span className="min-w-0">
                            <span className="bidi-isolate block truncate text-callout font-semibold">{person.username}</span>
                            <span className="bidi-isolate block truncate text-footnote text-label-secondary">{person.display_name}</span>
                          </span>
                        </Link>
                      </li>
                    ))}
                  </ul>
                </>
              ) : null}

              {search.data?.hashtags.length ? (
                <>
                  <h2 className="pb-2 pt-3 text-footnote font-semibold text-label-secondary">{t("search.tags")}</h2>
                  <ul className="flex flex-col">
                    {search.data.hashtags.map((tag) => (
                      <li key={tag.tag}>
                        <Link href={`/tags/${encodeURIComponent(tag.tag)}`} className="pressable flex items-center gap-3 py-2">
                          <span className="grid h-11 w-11 place-items-center rounded-full bg-fill-secondary text-title-3">#</span>
                          <span>
                            <span className="block text-callout font-semibold">#{tag.tag}</span>
                            <span className="block text-footnote text-label-secondary">
                              {t("post.likes", { count: tag.post_count })}
                            </span>
                          </span>
                        </Link>
                      </li>
                    ))}
                  </ul>
                </>
              ) : null}
            </>
          )}
        </section>
      ) : (
        <>
          {/* Trending, ranked by velocity rather than lifetime volume — a tag with
              300 posts today beats one with 10,000 posts last year. */}
          {trending.data?.length ? (
            <section className="pb-4">
              <h2 className="px-4 pb-2 text-footnote font-semibold text-label-secondary">{t("explore.trending")}</h2>
              <ul className="no-scrollbar flex gap-2 overflow-x-auto px-4">
                {trending.data.map((tag) => (
                  <li key={tag.tag}>
                    <Link
                      href={`/tags/${encodeURIComponent(tag.tag)}`}
                      className="pressable material-thin flex flex-col gap-0.5 rounded-md px-3 py-2"
                    >
                      <span className="whitespace-nowrap text-subhead font-semibold">#{tag.tag}</span>
                      <span className="text-caption text-label-secondary">
                        {compact(tag.post_count)} · ×{tag.velocity.toFixed(1)}
                      </span>
                    </Link>
                  </li>
                ))}
              </ul>
            </section>
          ) : null}

          {suggested.data?.length ? (
            <section className="pb-4">
              <h2 className="px-4 pb-2 text-footnote font-semibold text-label-secondary">{t("explore.suggested")}</h2>
              <ul className="no-scrollbar flex gap-3 overflow-x-auto px-4">
                {suggested.data.map((item) => (
                  <li key={item.user.id} className="w-[136px] shrink-0">
                    <div className="material-thin flex flex-col items-center gap-2 rounded-md p-3">
                      <Link href={`/${item.user.username}`}>
                        <Avatar src={item.user.avatar_url} name={item.user.display_name} size={64} verified={item.user.is_verified} />
                      </Link>
                      <span className="bidi-isolate w-full truncate text-center text-subhead font-semibold">{item.user.username}</span>
                      {/* Explainable recommendation: people trust "3 friends follow them"
                          far more than an unexplained suggestion. */}
                      <span className="line-clamp-2 text-center text-caption-2 text-label-secondary">
                        {item.mutual_count > 0
                          ? t("notif.andOthers", { name: `${item.mutual_count}`, count: item.mutual_count })
                          : item.reason.replace(/_/g, " ")}
                      </span>
                      <Button size="sm" variant="accent" fullWidth>{t("profile.follow")}</Button>
                    </div>
                  </li>
                ))}
              </ul>
            </section>
          ) : null}

          <div className="explore-grid">
            {posts.map((post, index) => {
              const media = post.media[0]?.media;
              return (
                <Link
                  key={post.id}
                  href={`/p/${post.id}`}
                  // Every fourth-and-a-bit cell is tall, which breaks the spreadsheet look.
                  className={`pressable relative ${index % 7 === 3 ? "feature" : ""}`}
                >
                  <SmartImage
                    src={media?.poster_url ?? media?.url}
                    alt={post.media[0]?.alt_text || post.caption.slice(0, 80) || "Post"}
                    blurhash={media?.blurhash}
                    averageColor={media?.average_color}
                    width={1}
                    height={index % 7 === 3 ? 2 : 1}
                    className="h-full w-full"
                  />
                  {post.kind === "reel" && (
                    <span className="absolute end-1.5 top-1.5 text-white drop-shadow" aria-label={t("nav.reels")}>
                      <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M8 5.5v13l11-6.5z" /></svg>
                    </span>
                  )}
                </Link>
              );
            })}
          </div>

          <div ref={sentinelRef} className="grid place-items-center py-8" aria-hidden="true">
            {grid.isFetchingNextPage && <Spinner />}
          </div>
        </>
      )}
    </>
  );
}
