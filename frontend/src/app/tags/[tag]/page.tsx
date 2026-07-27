"use client";

/** Hashtag page: top and recent tabs over the same tag. */

import { useInfiniteQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";

import { type PostOut } from "@/components/feed/PostCard";
import { NavigationBar } from "@/components/layout/Chrome";
import { EmptyState, SegmentedControl, Spinner } from "@/components/ui/primitives";
import { SmartImage } from "@/components/ui/SmartImage";
import { useInfiniteSentinel, useT } from "@/hooks";
import { cursorPaginated } from "@/lib/api";

export default function HashtagPage() {
  const params = useParams<{ tag: string }>();
  const tag = decodeURIComponent(params.tag);
  const { t } = useT();
  const [mode, setMode] = useState<"recent" | "top">("top");

  const query = useInfiniteQuery({
    queryKey: ["hashtag", tag, mode],
    ...cursorPaginated<PostOut>(`/hashtags/${encodeURIComponent(tag)}`, { limit: 24, mode }),
  });

  const posts = query.data?.pages.flatMap((page) => page.items) ?? [];
  const sentinelRef = useInfiniteSentinel(
    () => void query.fetchNextPage(),
    Boolean(query.hasNextPage) && !query.isFetchingNextPage,
  );

  return (
    <>
      <NavigationBar title={`#${tag}`} back={{ href: "/explore", label: t("nav.back") }} />

      <div className="px-4 pb-3">
        <SegmentedControl
          label={`#${tag}`}
          value={mode}
          onChange={setMode}
          options={[
            { value: "top", label: t("feed.forYou") },
            { value: "recent", label: t("search.recent") },
          ]}
        />
      </div>

      {query.isLoading ? (
        <div className="grid place-items-center py-12"><Spinner /></div>
      ) : posts.length === 0 ? (
        <EmptyState title={t("search.noResults", { query: `#${tag}` })} />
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
