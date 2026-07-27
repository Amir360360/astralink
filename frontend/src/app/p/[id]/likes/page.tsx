"use client";
import { useParams } from "next/navigation";

import { UserList } from "@/components/feed/UserList";
import { useT } from "@/hooks";

export default function PostLikesPage() {
  const params = useParams<{ id: string }>();
  const { t } = useT();
  return <UserList title={t("post.like")} path={`/posts/${params.id}/likes`} backHref={`/p/${params.id}`} />;
}
