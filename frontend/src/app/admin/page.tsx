"use client";

/** Admin dashboard: metrics and the priority-ordered moderation queue. */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { NavigationBar } from "@/components/layout/Chrome";
import { Avatar, Button, EmptyState, SegmentedControl, Spinner } from "@/components/ui/primitives";
import { useT } from "@/hooks";
import { api } from "@/lib/api";
import { useSession } from "@/store/session";

interface Metrics {
  users_total: number;
  users_active_24h: number;
  users_new_24h: number;
  posts_total: number;
  posts_24h: number;
  messages_24h: number;
  reports_open: number;
  reports_backlog_hours: number;
  media_processing: number;
  media_failed: number;
}
interface Report {
  id: string;
  target_type: string;
  target_id: string;
  reason: string;
  state: string;
  details: string;
  priority: number;
  duplicate_count: number;
  automated_score: number | null;
  reporter: { username: string; display_name: string; avatar_url: string | null } | null;
  target_owner: { username: string; display_name: string; avatar_url: string | null } | null;
  snapshot: { text?: string };
  created_at: string;
}

export default function AdminPage() {
  const { t, relative, compact } = useT();
  const queryClient = useQueryClient();
  const user = useSession((state) => state.user);
  const [tab, setTab] = useState<"queue" | "metrics">("queue");

  const metrics = useQuery({
    queryKey: ["admin-metrics"],
    queryFn: () => api.get<Metrics>("/admin/metrics"),
    enabled: Boolean(user?.is_staff),
    refetchInterval: 30_000,
  });

  const queue = useQuery({
    queryKey: ["admin-queue"],
    queryFn: () => api.get<{ items: Report[] }>("/admin/reports", { query: { limit: 30 } }),
    enabled: Boolean(user?.is_staff),
  });

  const resolve = useMutation({
    mutationFn: ({ id, verdict }: { id: string; verdict: string }) =>
      api.post(`/admin/reports/${id}/resolve`, { verdict, note: `Resolved via dashboard: ${verdict}` }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["admin-queue"] });
      void queryClient.invalidateQueries({ queryKey: ["admin-metrics"] });
    },
  });

  // Guarded on the client for UX; the API enforces it regardless, which is the check
  // that actually matters.
  if (!user?.is_staff) {
    return (
      <>
        <NavigationBar title="Admin" back={{ href: "/settings", label: t("nav.back") }} />
        <EmptyState title="Staff access required" hint="This account does not have staff permissions." />
      </>
    );
  }

  return (
    <>
      <NavigationBar title="Admin" back={{ href: "/settings", label: t("nav.back") }} />

      <div className="px-4 pb-4">
        <SegmentedControl
          label="Admin"
          value={tab}
          onChange={setTab}
          options={[
            { value: "queue", label: `Queue${metrics.data?.reports_open ? ` (${metrics.data.reports_open})` : ""}` },
            { value: "metrics", label: "Metrics" },
          ]}
        />
      </div>

      {tab === "metrics" &&
        (metrics.isLoading ? (
          <div className="grid place-items-center py-12"><Spinner /></div>
        ) : metrics.data ? (
          <div className="grid grid-cols-2 gap-2 px-4">
            <Stat label="Users" value={compact(metrics.data.users_total)} />
            <Stat label="Active 24h" value={compact(metrics.data.users_active_24h)} />
            <Stat label="New 24h" value={compact(metrics.data.users_new_24h)} />
            <Stat label="Posts" value={compact(metrics.data.posts_total)} />
            <Stat label="Posts 24h" value={compact(metrics.data.posts_24h)} />
            <Stat label="Messages 24h" value={compact(metrics.data.messages_24h)} />
            <Stat
              label="Open reports"
              value={compact(metrics.data.reports_open)}
              tone={metrics.data.reports_open > 50 ? "warn" : undefined}
            />
            <Stat
              label="Backlog"
              value={`${metrics.data.reports_backlog_hours.toFixed(1)}h`}
              tone={metrics.data.reports_backlog_hours > 24 ? "warn" : undefined}
            />
            <Stat label="Media processing" value={compact(metrics.data.media_processing)} />
            <Stat
              label="Media failed"
              value={compact(metrics.data.media_failed)}
              tone={metrics.data.media_failed > 0 ? "warn" : undefined}
            />
          </div>
        ) : null)}

      {tab === "queue" &&
        (queue.isLoading ? (
          <div className="grid place-items-center py-12"><Spinner /></div>
        ) : !queue.data?.items.length ? (
          <EmptyState title="Queue is empty" hint="No open reports." />
        ) : (
          <ul className="flex flex-col gap-3 px-4">
            {queue.data.items.map((report) => (
              <li key={report.id} className="flex flex-col gap-3 rounded-md bg-elevated p-4">
                <div className="flex items-start gap-3">
                  <span className="rounded-sm bg-red-quiet px-2 py-0.5 text-caption font-semibold text-red-text">
                    P{report.priority}
                  </span>
                  <div className="min-w-0 flex-1">
                    <p className="text-subhead font-semibold">
                      {report.reason.replace(/_/g, " ")} · {report.target_type}
                    </p>
                    <p className="text-caption text-label-secondary">
                      {relative(report.created_at)}
                      {report.duplicate_count > 1 && ` · ${report.duplicate_count} reports`}
                      {report.automated_score != null &&
                        report.automated_score > 0 &&
                        ` · auto ${report.automated_score.toFixed(2)}`}
                    </p>
                  </div>
                </div>

                {/* Snapshot, not live content: what was reported may have been edited since. */}
                {report.snapshot.text && (
                  <blockquote className="rounded-sm bg-fill-quaternary p-2 text-footnote text-label-secondary">
                    {report.snapshot.text.slice(0, 240)}
                  </blockquote>
                )}

                <div className="flex items-center gap-3 text-caption text-label-secondary">
                  {report.reporter && (
                    <span className="flex items-center gap-1.5">
                      <Avatar src={report.reporter.avatar_url} name={report.reporter.display_name} size={20} />
                      {report.reporter.username}
                    </span>
                  )}
                  <span>→</span>
                  {report.target_owner && (
                    <span className="flex items-center gap-1.5">
                      <Avatar src={report.target_owner.avatar_url} name={report.target_owner.display_name} size={20} />
                      {report.target_owner.username}
                    </span>
                  )}
                </div>

                <div className="flex flex-wrap gap-2">
                  <Button size="sm" variant="filled" onClick={() => resolve.mutate({ id: report.id, verdict: "no_action" })}>
                    Dismiss
                  </Button>
                  <Button size="sm" variant="filled" onClick={() => resolve.mutate({ id: report.id, verdict: "warning" })}>
                    Warn
                  </Button>
                  <Button size="sm" variant="destructive" onClick={() => resolve.mutate({ id: report.id, verdict: "content_removed" })}>
                    Remove
                  </Button>
                  <Button size="sm" variant="destructive" onClick={() => resolve.mutate({ id: report.id, verdict: "shadow_ban" })}>
                    Shadow-ban
                  </Button>
                </div>
              </li>
            ))}
          </ul>
        ))}
      <div className="h-8" />
    </>
  );
}

function Stat({ label, value, tone }: { label: string; value: string; tone?: "warn" }) {
  return (
    <div className="rounded-md bg-elevated p-4">
      <p className="text-caption text-label-secondary">{label}</p>
      <p className={`pt-0.5 text-title-3 ${tone === "warn" ? "text-orange-text" : ""}`}>{value}</p>
    </div>
  );
}
