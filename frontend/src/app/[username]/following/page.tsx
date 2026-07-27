"use client";
import { useQuery } from "@tanstack/react-query";
import { useParams } from "next/navigation";

import { UserList } from "@/components/feed/UserList";
import { Spinner } from "@/components/ui/primitives";
import { useT } from "@/hooks";
import { api } from "@/lib/api";

export default function FollowingPage() {
  const params = useParams<{ username: string }>();
  const { t } = useT();
  // The follows endpoints are keyed by ID, so the username has to be resolved first.
  const { data } = useQuery({
    queryKey: ["profile", params.username],
    queryFn: () => api.get<{ id: string }>(`/users/${params.username}`),
  });
  if (!data) return <div className="grid place-items-center py-16"><Spinner /></div>;
  return (
    <UserList
      title={t("profile.following")}
      path={`/follows/${data.id}/following`}
      backHref={`/${params.username}`}
    />
  );
}
