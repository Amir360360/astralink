"use client";

/** Shared paginated user list — followers, following, and "who liked this". */

import { useInfiniteQuery } from "@tanstack/react-query";
import Link from "next/link";

import { NavigationBar } from "@/components/layout/Chrome";
import { Avatar, EmptyState, Spinner } from "@/components/ui/primitives";
import { useInfiniteSentinel, useT } from "@/hooks";
import { cursorPaginated } from "@/lib/api";

interface Brief {
  id: string;
  username: string;
  display_name: string;
  avatar_url: string | null;
  is_verified: boolean;
}

export function UserList({
  title,
  path,
  backHref,
}: {
  title: string;
  path: string;
  backHref: string;
}) {
  const { t } = useT();
  const query = useInfiniteQuery({
    queryKey: ["user-list", path],
    ...cursorPaginated<Brief>(path, { limit: 30 }),
  });

  const users = query.data?.pages.flatMap((page) => page.items) ?? [];
  const sentinelRef = useInfiniteSentinel(
    () => void query.fetchNextPage(),
    Boolean(query.hasNextPage) && !query.isFetchingNextPage,
  );

  return (
    <>
      <NavigationBar title={title} back={{ href: backHref, label: t("nav.back") }} />
      {query.isLoading ? (
        <div className="grid place-items-center py-12"><Spinner /></div>
      ) : users.length === 0 ? (
        <EmptyState title={t("state.notFound")} />
      ) : (
        <ul>
          {users.map((user) => (
            <li key={user.id}>
              <Link href={`/${user.username}`} className="pressable hairline-b flex items-center gap-3 px-4 py-2.5">
                <Avatar src={user.avatar_url} name={user.display_name} size={44} verified={user.is_verified} />
                <span className="min-w-0">
                  <span className="bidi-isolate block truncate text-callout font-semibold">{user.username}</span>
                  <span className="bidi-isolate block truncate text-footnote text-label-secondary">{user.display_name}</span>
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}
      <div ref={sentinelRef} className="grid place-items-center py-6" aria-hidden="true">
        {query.isFetchingNextPage && <Spinner />}
      </div>
    </>
  );
}
