"use client";

/**
 * Composer.
 *
 * One deliberate constraint: **alt text is required before publishing.** The button stays
 * disabled until every image is described, or the author explicitly ticks "no description
 * needed". Making it optional means it never gets written, and an undescribed photo is
 * invisible to anyone using a screen reader.
 */

import { useRouter } from "next/navigation";
import { useRef, useState } from "react";

import { NavigationBar } from "@/components/layout/Chrome";
import { Button, Field, Spinner, Toggle } from "@/components/ui/primitives";
import { useT } from "@/hooks";
import { ApiError, api, uploadMedia } from "@/lib/api";

interface Draft {
  file: File;
  preview: string;
  mediaId?: string;
  altText: string;
  noAltNeeded: boolean;
  progress: number;
}

export default function CreatePage() {
  const { t } = useT();
  const router = useRouter();
  const fileInput = useRef<HTMLInputElement>(null);

  const [drafts, setDrafts] = useState<Draft[]>([]);
  const [caption, setCaption] = useState("");
  const [visibility, setVisibility] = useState("public");
  const [commentsEnabled, setCommentsEnabled] = useState(true);
  const [hideLikes, setHideLikes] = useState(false);
  const [publishing, setPublishing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const addFiles = async (files: FileList) => {
    const accepted = Array.from(files).slice(0, 10 - drafts.length);
    const next: Draft[] = accepted.map((file) => ({
      file,
      preview: URL.createObjectURL(file),
      altText: "",
      noAltNeeded: false,
      progress: 0,
    }));
    setDrafts((current) => [...current, ...next]);

    // Upload immediately so the wait overlaps with writing the caption, rather than
    // stacking up after the user hits Share.
    for (const draft of next) {
      try {
        const { media_id } = await uploadMedia(draft.file, {
          onProgress: (fraction) =>
            setDrafts((current) =>
              current.map((item) => (item.file === draft.file ? { ...item, progress: fraction } : item)),
            ),
        });
        setDrafts((current) =>
          current.map((item) => (item.file === draft.file ? { ...item, mediaId: media_id, progress: 1 } : item)),
        );
      } catch (caught) {
        setError(caught instanceof ApiError ? caught.message : t("state.error"));
      }
    }
  };

  const allUploaded = drafts.length > 0 && drafts.every((draft) => draft.mediaId);
  const allDescribed = drafts.every((draft) => draft.altText.trim() || draft.noAltNeeded);
  const canPublish = allUploaded && allDescribed && !publishing;

  const publish = async () => {
    setPublishing(true);
    setError(null);
    try {
      const post = await api.post<{ id: string }>("/posts", {
        kind: drafts.length > 1 ? "carousel" : "image",
        media: drafts.map((draft) => ({
          media_id: draft.mediaId,
          alt_text: draft.noAltNeeded ? "" : draft.altText.trim(),
        })),
        caption,
        visibility,
        comments_enabled: commentsEnabled,
        hide_like_count: hideLikes,
      });
      router.replace(`/p/${post.id}`);
    } catch (caught) {
      setError(caught instanceof ApiError ? caught.message : t("state.error"));
      setPublishing(false);
    }
  };

  return (
    <>
      <NavigationBar
        title={t("composer.title")}
        back={{ href: "/", label: t("action.cancel") }}
        trailing={
          <Button variant="plain" disabled={!canPublish} loading={publishing} onClick={() => void publish()}>
            {t("composer.publish")}
          </Button>
        }
      />

      {error && (
        <p role="alert" className="mx-4 rounded-md bg-red-quiet px-3 py-2 text-center text-footnote text-red-text">
          {error}
        </p>
      )}

      <div className="flex flex-col gap-5 px-4 py-4">
        {drafts.length === 0 ? (
          <button
            type="button"
            onClick={() => fileInput.current?.click()}
            className="pressable grid aspect-[4/5] w-full place-items-center rounded-lg border-2 border-dashed border-separator-strong text-label-secondary"
          >
            <span className="flex flex-col items-center gap-2">
              <svg width="34" height="34" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
                <rect x="3.5" y="5.5" width="17" height="13" rx="2.5" />
                <circle cx="9" cy="10" r="1.6" />
                <path d="M4 16l4.5-4 4 3.5 3-2.5 4 3.5" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
              <span className="text-callout">Choose photos or video</span>
              <span className="text-caption">Up to 10 items</span>
            </span>
          </button>
        ) : (
          <ul className="flex flex-col gap-4">
            {drafts.map((draft, position) => (
              <li key={draft.preview} className="flex flex-col gap-2">
                <div className="relative overflow-hidden rounded-md">
                  <img src={draft.preview} alt="" className="w-full" />
                  {draft.progress < 1 && (
                    <div className="material-thick absolute inset-0 grid place-items-center">
                      <span className="flex flex-col items-center gap-2">
                        <Spinner />
                        <span className="text-footnote">
                          {t("composer.uploading", { percent: Math.round(draft.progress * 100) })}
                        </span>
                      </span>
                    </div>
                  )}
                </div>

                {/* Required, not optional — see the note at the top of the file. */}
                <Field
                  label={`${t("post.altText")} ${position + 1}`}
                  value={draft.altText}
                  onChange={(event) =>
                    setDrafts((current) =>
                      current.map((item, index) =>
                        index === position ? { ...item, altText: event.target.value } : item,
                      ),
                    )
                  }
                  disabled={draft.noAltNeeded}
                  hint={t("post.altRequired")}
                  error={
                    !draft.altText.trim() && !draft.noAltNeeded ? t("post.altRequired") : undefined
                  }
                />
                <Toggle
                  label="No description needed"
                  checked={draft.noAltNeeded}
                  onChange={(next) =>
                    setDrafts((current) =>
                      current.map((item, index) =>
                        index === position ? { ...item, noAltNeeded: next } : item,
                      ),
                    )
                  }
                />
              </li>
            ))}
          </ul>
        )}

        <input
          ref={fileInput}
          type="file"
          accept="image/*,video/*"
          multiple
          className="visually-hidden"
          onChange={(event) => {
            if (event.target.files) void addFiles(event.target.files);
          }}
        />

        <label className="flex flex-col gap-1.5">
          <span className="text-footnote font-medium text-label-secondary">{t("composer.caption")}</span>
          <textarea
            value={caption}
            onChange={(event) => setCaption(event.target.value)}
            rows={4}
            maxLength={2200}
            placeholder={t("composer.caption")}
            className="resize-none rounded-md bg-fill-tertiary px-3 py-2 text-body outline-none placeholder:text-label-secondary focus:shadow-[inset_0_0_0_1.5px_var(--accent-1)]"
          />
          <span className="self-end text-caption text-label-secondary">{caption.length}/2200</span>
        </label>

        <fieldset className="flex flex-col gap-2">
          <legend className="pb-1 text-footnote font-medium text-label-secondary">
            {t("composer.advanced")}
          </legend>
          <div className="rounded-md bg-elevated px-4">
            <Toggle
              label={t("composer.hideLikes")}
              checked={hideLikes}
              onChange={setHideLikes}
            />
            <Toggle
              label={t("composer.disableComments")}
              checked={!commentsEnabled}
              onChange={(next) => setCommentsEnabled(!next)}
            />
          </div>
          <label className="flex items-center justify-between gap-4 rounded-md bg-elevated px-4 py-3">
            <span className="text-callout">Audience</span>
            <select
              value={visibility}
              onChange={(event) => setVisibility(event.target.value)}
              className="rounded-sm bg-fill-tertiary px-2 py-1.5 text-callout"
            >
              <option value="public">Everyone</option>
              <option value="followers">Followers</option>
              <option value="close_friends">{t("story.closeFriends")}</option>
              <option value="private">Only me</option>
            </select>
          </label>
        </fieldset>
      </div>
    </>
  );
}
