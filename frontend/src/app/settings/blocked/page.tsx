"use client";

import { RestrictionList } from "@/components/settings/RestrictionList";
import { useT } from "@/hooks";

export default function BlockedPage() {
  const { t } = useT();
  return (
    <RestrictionList
      title={t("settings.blocked")}
      queryKey="blocked"
      listPath="/users/me/blocked"
      removePath={(userId) => `/users/${userId}/block`}
      removeLabel={t("settings.unblock")}
      emptyTitle={t("settings.noBlocked")}
      emptyHint={t("settings.noBlockedHint")}
      footnote={t("settings.blockedHint")}
    />
  );
}
