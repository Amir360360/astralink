"use client";

/**
 * Edit profile.
 *
 * Two things worth knowing about this screen. First, the server is authoritative: it
 * clamps lengths, normalises the username and can reject either, so the form takes its
 * post-save state from the response rather than from what the user typed. Second, the
 * avatar upload is a two-step flow — the file goes to object storage through a presigned
 * URL, then `PUT /users/me/avatar` attaches the resulting media ID. The browser never
 * proxies image bytes through the API.
 */

import { useRouter } from "next/navigation";
import { useState } from "react";

import { Group, SettingsScreen, StatusLine } from "@/components/settings/Shell";
import { Avatar, Button, Field } from "@/components/ui/primitives";
import { useT } from "@/hooks";
import { ApiError, api, uploadMedia } from "@/lib/api";
import { useSession } from "@/store/session";

const MAX_LINKS = 5;

export default function EditProfilePage() {
  const { t } = useT();
  const router = useRouter();
  const user = useSession((state) => state.user);
  const patchProfile = useSession((state) => state.patchProfile);
  const hydrate = useSession((state) => state.hydrate);

  const [displayName, setDisplayName] = useState(user?.display_name ?? "");
  const [username, setUsername] = useState(user?.username ?? "");
  const [bio, setBio] = useState(user?.bio ?? "");
  const [pronouns, setPronouns] = useState(user?.pronouns ?? "");
  const [location, setLocation] = useState(user?.location ?? "");
  const [links, setLinks] = useState<{ title: string; url: string }[]>(user?.links ?? []);
  const [saving, setSaving] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [status, setStatus] = useState<{ tone: "ok" | "error"; text: string } | null>(null);

  if (!user) return null;

  const save = async () => {
    setSaving(true);
    setStatus(null);
    try {
      await patchProfile({
        display_name: displayName,
        username: username === user.username ? undefined : username,
        bio,
        pronouns: pronouns || null,
        location: location || null,
        // Drop half-filled rows rather than sending a link with no URL.
        links: links.filter((link) => link.title.trim() && link.url.trim()),
      });
      setStatus({ tone: "ok", text: t("settings.saved") });
    } catch (error) {
      setStatus({
        tone: "error",
        text: error instanceof ApiError ? error.message : t("state.error"),
      });
    } finally {
      setSaving(false);
    }
  };

  const changeAvatar = async (file: File) => {
    setUploading(true);
    setStatus(null);
    try {
      const { media_id } = await uploadMedia(file, { kind: "avatar" });
      await api.put("/users/me/avatar", { media_id });
      await hydrate();
      setStatus({ tone: "ok", text: t("settings.avatarUpdated") });
    } catch (error) {
      setStatus({
        tone: "error",
        text: error instanceof ApiError ? error.message : t("state.error"),
      });
    } finally {
      setUploading(false);
    }
  };

  return (
    <SettingsScreen title={t("settings.editProfile")} backLabel={t("settings.title")}>
      <Group>
        <div className="flex items-center gap-4 py-4">
          <Avatar src={user.avatar_url} name={user.display_name} size={64} />
          <div className="flex flex-col items-start gap-1">
            <label className="pressable cursor-pointer text-callout text-accent-2">
              {uploading ? t("settings.uploading") : t("settings.changePhoto")}
              <input
                type="file"
                accept="image/*"
                className="sr-only"
                disabled={uploading}
                onChange={(event) => {
                  const file = event.target.files?.[0];
                  if (file) void changeAvatar(file);
                }}
              />
            </label>
            <span className="text-caption text-label-secondary">{t("settings.photoHint")}</span>
          </div>
        </div>
      </Group>

      <Group title={t("settings.basics")}>
        <div className="flex flex-col gap-4 py-4">
          <Field
            label={t("settings.displayName")}
            value={displayName}
            maxLength={64}
            onChange={(event) => setDisplayName(event.target.value)}
          />
          <Field
            label={t("settings.username")}
            value={username}
            maxLength={30}
            hint={t("settings.usernameHint")}
            onChange={(event) => setUsername(event.target.value)}
          />
          <div className="flex flex-col gap-1.5">
            <label htmlFor="bio-field" className="text-footnote font-medium text-label-secondary">
              {t("settings.bio")}
            </label>
            <textarea
              id="bio-field"
              rows={3}
              value={bio}
              maxLength={500}
              onChange={(event) => setBio(event.target.value)}
              className="resize-none rounded-md bg-fill-tertiary px-3 py-2 text-body outline-none placeholder:text-label-secondary focus:shadow-[inset_0_0_0_1.5px_var(--accent-1)]"
            />
            <span className="self-end text-caption text-label-secondary">{bio.length}/500</span>
          </div>
          <Field
            label={t("settings.pronouns")}
            value={pronouns}
            maxLength={32}
            onChange={(event) => setPronouns(event.target.value)}
          />
          <Field
            label={t("settings.location")}
            value={location}
            maxLength={96}
            onChange={(event) => setLocation(event.target.value)}
          />
        </div>
      </Group>

      <Group title={t("settings.links")} footnote={t("settings.linksHint")}>
        <div className="flex flex-col gap-4 py-4">
          {links.map((link, index) => (
            <div key={index} className="flex flex-col gap-2">
              <Field
                label={t("settings.linkTitle")}
                value={link.title}
                maxLength={48}
                onChange={(event) =>
                  setLinks(
                    links.map((item, position) =>
                      position === index ? { ...item, title: event.target.value } : item,
                    ),
                  )
                }
              />
              <Field
                label={t("settings.linkUrl")}
                type="url"
                inputMode="url"
                value={link.url}
                placeholder="https://"
                onChange={(event) =>
                  setLinks(
                    links.map((item, position) =>
                      position === index ? { ...item, url: event.target.value } : item,
                    ),
                  )
                }
              />
              <Button
                variant="plain"
                onClick={() => setLinks(links.filter((_, position) => position !== index))}
              >
                {t("settings.removeLink")}
              </Button>
            </div>
          ))}
          {links.length < MAX_LINKS && (
            <Button variant="tinted" onClick={() => setLinks([...links, { title: "", url: "" }])}>
              {t("settings.addLink")}
            </Button>
          )}
        </div>
      </Group>

      <div className="px-4">
        <Button variant="filled" fullWidth loading={saving} onClick={() => void save()}>
          {t("action.save")}
        </Button>
        {status && <StatusLine tone={status.tone}>{status.text}</StatusLine>}
        <Button variant="plain" fullWidth onClick={() => router.push(`/${user.username}`)}>
          {t("settings.viewProfile")}
        </Button>
      </div>
    </SettingsScreen>
  );
}
