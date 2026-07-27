"use client";

/**
 * Download your data.
 *
 * The export is built by a background worker and delivered by email, because assembling
 * every post, message and media reference for an account is not something to do inside a
 * request. So this screen's job is narrow: explain what is included, request the export,
 * and then say plainly that the answer will arrive by email rather than pretending to show
 * progress it cannot observe.
 */

import { useMutation } from "@tanstack/react-query";

import { Group, SettingsScreen, StatusLine } from "@/components/settings/Shell";
import { Button } from "@/components/ui/primitives";
import { useT } from "@/hooks";
import { ApiError, api } from "@/lib/api";
import { useSession } from "@/store/session";

const INCLUDED: ("export.profile" | "export.posts" | "export.messages" | "export.social" | "export.media")[] = [
  "export.profile",
  "export.posts",
  "export.messages",
  "export.social",
  "export.media",
];

export default function DataExportPage() {
  const { t } = useT();
  const user = useSession((state) => state.user);

  const request = useMutation({
    mutationFn: () => api.post<{ ok: boolean; message: string }>("/users/me/export"),
  });

  const verified = Boolean(user?.email);

  return (
    <SettingsScreen title={t("settings.dataExport")} backLabel={t("settings.title")}>
      <Group title={t("export.included")} footnote={t("export.footnote")}>
        <ul className="py-3">
          {INCLUDED.map((item) => (
            <li key={item} className="flex items-start gap-2.5 py-1.5 text-callout">
              <svg
                width="18"
                height="18"
                viewBox="0 0 24 24"
                fill="none"
                aria-hidden="true"
                className="mt-0.5 shrink-0 text-green-text"
              >
                <path
                  d="M5 13l4 4L19 7"
                  stroke="currentColor"
                  strokeWidth="2.2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
              <span>{t(item)}</span>
            </li>
          ))}
        </ul>
      </Group>

      <div className="px-4">
        <Button
          variant="filled"
          fullWidth
          disabled={!verified}
          loading={request.isPending}
          onClick={() => request.mutate()}
        >
          {t("export.request")}
        </Button>

        {!verified && <StatusLine tone="error">{t("export.needsEmail")}</StatusLine>}

        {request.isSuccess && (
          <StatusLine tone="ok">{request.data?.message ?? t("export.queued")}</StatusLine>
        )}
        {request.isError && (
          <StatusLine tone="error">
            {request.error instanceof ApiError ? request.error.message : t("state.error")}
          </StatusLine>
        )}
      </div>
    </SettingsScreen>
  );
}
