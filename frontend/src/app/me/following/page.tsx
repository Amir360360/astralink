"use client";
import { UserList } from "@/components/feed/UserList";
import { useT } from "@/hooks";
import { useSession } from "@/store/session";

export default function MyFollowingPage() {
  const { t } = useT();
  const user = useSession((state) => state.user);
  if (!user) return null;
  return <UserList title={t("profile.following")} path={`/follows/${user.id}/following`} backHref="/me" />;
}
