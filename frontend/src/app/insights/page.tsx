"use client";

/** Creator insights: reach, impressions, growth and best-time-to-post. */

import { useQuery } from "@tanstack/react-query";

import { NavigationBar } from "@/components/layout/Chrome";
import { EmptyState, SegmentedControl, Spinner } from "@/components/ui/primitives";
import { useT } from "@/hooks";
import { api } from "@/lib/api";
import { useState } from "react";

interface Summary {
  reach: number;
  impressions: number;
  profile_visits: number;
  follower_delta: number;
  engagement_rate: number;
  period_days: number;
}
interface Audience {
  series: { date: string; followers: number; gained: number }[];
  best_hours_utc: number[];
  top_locales: Record<string, number>;
}

export default function InsightsPage() {
  const { t, compact } = useT();
  const [days, setDays] = useState<"7" | "28" | "90">("28");

  const summary = useQuery({
    queryKey: ["insights", days],
    queryFn: () => api.get<Summary>("/insights/account", { query: { days } }),
  });
  const audience = useQuery({
    queryKey: ["audience", days],
    queryFn: () => api.get<Audience>("/insights/audience", { query: { days: Math.max(7, Number(days)) } }),
  });

  return (
    <>
      <NavigationBar title={t("nav.insights")} back={{ href: "/me", label: t("nav.back") }} />

      <div className="px-4 pb-4">
        <SegmentedControl
          label={t("nav.insights")}
          value={days}
          onChange={setDays}
          options={[
            { value: "7", label: "7d" },
            { value: "28", label: "28d" },
            { value: "90", label: "90d" },
          ]}
        />
      </div>

      {summary.isLoading ? (
        <div className="grid place-items-center py-12"><Spinner /></div>
      ) : !summary.data ? (
        <EmptyState title={t("state.error")} />
      ) : (
        <div className="grid grid-cols-2 gap-2 px-4">
          <Metric label="Reach" value={compact(summary.data.reach)} />
          <Metric label="Impressions" value={compact(summary.data.impressions)} />
          <Metric label="Profile visits" value={compact(summary.data.profile_visits)} />
          <Metric
            label="New followers"
            value={`${summary.data.follower_delta >= 0 ? "+" : ""}${compact(summary.data.follower_delta)}`}
          />
          <Metric
            label="Engagement rate"
            value={`${(summary.data.engagement_rate * 100).toFixed(1)}%`}
            span
          />
        </div>
      )}

      {audience.data && (
        <>
          <section className="px-4 pt-6">
            <h2 className="pb-2 text-footnote font-semibold uppercase tracking-wide text-label-secondary">
              Follower growth
            </h2>
            <FollowerChart series={audience.data.series} />
          </section>

          <section className="px-4 pt-6">
            <h2 className="pb-2 text-footnote font-semibold uppercase tracking-wide text-label-secondary">
              Best times to post (UTC)
            </h2>
            <p className="pb-2 text-footnote text-label-secondary">
              Derived from when your own posts earned the most engagement — not a generic heuristic.
            </p>
            <ul className="flex flex-wrap gap-2">
              {audience.data.best_hours_utc.map((hour) => (
                <li key={hour} className="rounded-sm bg-accent-quiet px-2.5 py-1 text-footnote font-medium text-accent-2">
                  {String(hour).padStart(2, "0")}:00
                </li>
              ))}
            </ul>
          </section>
        </>
      )}
      <div className="h-8" />
    </>
  );
}

function Metric({ label, value, span }: { label: string; value: string; span?: boolean }) {
  return (
    <div className={`rounded-md bg-elevated p-4 ${span ? "col-span-2" : ""}`}>
      <p className="text-caption text-label-secondary">{label}</p>
      <p className="pt-0.5 text-title-2">{value}</p>
    </div>
  );
}

/** Inline SVG sparkline. A charting library would be ~60 KB for one line. */
function FollowerChart({ series }: { series: { date: string; followers: number }[] }) {
  if (series.length < 2) {
    return <p className="py-6 text-center text-footnote text-label-secondary">Not enough data yet</p>;
  }
  const values = series.map((point) => point.followers);
  const min = Math.min(...values);
  const max = Math.max(...values);
  const range = max - min || 1;
  const points = series
    .map((point, index) => {
      const x = (index / (series.length - 1)) * 100;
      const y = 100 - ((point.followers - min) / range) * 100;
      return `${x.toFixed(2)},${y.toFixed(2)}`;
    })
    .join(" ");

  return (
    <figure className="rounded-md bg-elevated p-4">
      <svg
        viewBox="0 0 100 100"
        preserveAspectRatio="none"
        className="h-32 w-full"
        role="img"
        aria-label={`Follower growth from ${min} to ${max} over ${series.length} days`}
      >
        <polyline
          points={points}
          fill="none"
          stroke="var(--accent-2)"
          strokeWidth="1.5"
          vectorEffect="non-scaling-stroke"
          strokeLinejoin="round"
        />
      </svg>
      <figcaption className="flex justify-between pt-2 text-caption text-label-secondary">
        <span>{series[0]?.date}</span>
        <span>{series[series.length - 1]?.date}</span>
      </figcaption>
    </figure>
  );
}
