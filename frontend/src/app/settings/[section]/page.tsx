"use client";

/**
 * Catch-all for settings URLs that do not have a screen.
 *
 * All eight of the linked sub-pages now exist as real routes, so anything landing here is
 * either a typo or a section someone has linked to before building it. Rather than a bare
 * 404, this names the endpoints that already work so the gap is specific.
 */

import { useParams } from "next/navigation";

import { NotBuilt } from "@/components/ui/NotBuilt";

const SECTIONS: Record<string, { title: string; endpoints: string[] }> = {
  // Nothing here today. Keeping the map (rather than deleting it) means the next
  // half-built section gets an honest screen instead of a dead link — add an entry
  // alongside the `<Row href="/settings/…">` that points at it.
};

export default function SettingsSectionPage() {
  const params = useParams<{ section: string }>();
  const section = SECTIONS[params.section];
  return (
    <NotBuilt
      title={section?.title ?? "Settings"}
      endpoints={section?.endpoints ?? []}
      backHref="/settings"
    />
  );
}
