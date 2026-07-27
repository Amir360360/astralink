"use client";

import { RestrictionList } from "@/components/settings/RestrictionList";
import { useT } from "@/hooks";

export default function MutedPage() {
  const { t } = useT();
  return (
    <RestrictionList
      title={t("settings.muted")}
      queryKey="muted"
      listPath="/users/me/muted"
      removePath={(userId) => `/users/${userId}/mute`}
      removeLabel={t("settings.unmute")}
      emptyTitle={t("settings.noMuted")}
      emptyHint={t("settings.noMutedHint")}
      footnote={t("settings.mutedHint")}
    />
  );
}
