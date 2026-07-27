"use client";
import { UserList } from "@/components/feed/UserList";
import { useT } from "@/hooks";
import { useSession } from "@/store/session";

export default function MyFollowersPage() {
  const { t } = useT();
  const user = useSession((state) => state.user);
  if (!user) return null;
  return <UserList title={t("profile.followers")} path={`/follows/${user.id}/followers`} backHref="/me" />;
}
