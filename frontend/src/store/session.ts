"use client";

/**
 * Session and preference store.
 *
 * Zustand rather than Context: theme, locale and accent are read by almost every
 * component, and a Context change re-renders the whole subtree. Zustand's selector
 * subscriptions mean a theme flip does not re-render the message list.
 *
 * Theme and accent are applied as attributes on `<html>`, so CSS owns the actual
 * switch. React never touches a colour value — see `tokens.css`.
 */

import { create } from "zustand";
import { persist } from "zustand/middleware";

import { api, tokens } from "@/lib/api";
import { realtime, topicFor } from "@/lib/realtime";
import type { Locale } from "@/i18n";
import { dir } from "@/i18n";

/**
 * Mirrors the settings-relevant subset of `UserPrivate` in
 * `backend/app/schemas/user.py`. Keep the two in step — the settings screens read
 * these directly, and an earlier version of this interface omitted the privacy
 * fields, which is why those toggles used to be hard-coded to a guessed value.
 */
export interface CurrentUser {
  id: string;
  username: string;
  display_name: string;
  avatar_url: string | null;
  cover_url: string | null;
  bio: string;
  pronouns: string | null;
  location: string | null;
  links: { title: string; url: string }[];
  is_verified: boolean;
  is_staff: boolean;
  is_private: boolean;
  accent_hue: number;
  locale: Locale;
  theme: "system" | "light" | "dark";
  timezone: string;
  unread_notification_count: number;
  account_type: string;
  status: string;
  email: string | null;
  totp_enabled: boolean;
  presence_privacy: "everyone" | "followers" | "nobody";
  read_receipts_enabled: boolean;
  allow_message_requests: boolean;
  hide_like_counts: boolean;
  comment_keyword_filters: string[];
}

interface SessionState {
  user: CurrentUser | null;
  loading: boolean;
  theme: "system" | "light" | "dark";
  locale: Locale;
  accentHue: number;
  unreadChats: number;

  hydrate: () => Promise<void>;
  signIn: (identifier: string, password: string) => Promise<{ mfaToken?: string }>;
  completeMfa: (mfaToken: string, code: string) => Promise<void>;
  signOut: () => Promise<void>;
  setTheme: (theme: "system" | "light" | "dark") => void;
  setLocale: (locale: Locale) => void;
  setAccentHue: (hue: number) => void;
  setUnreadChats: (count: number) => void;
  applyAppearance: () => void;
  /** PATCH /users/me and store the response, so the UI reflects what the server kept. */
  patchProfile: (changes: Record<string, unknown>) => Promise<CurrentUser>;
}

export const useSession = create<SessionState>()(
  persist(
    (set, get) => ({
      user: null,
      loading: true,
      theme: "system",
      locale: "en",
      accentHue: 250,
      unreadChats: 0,

      /** Resolve the stored token into a user, or clear it if it no longer works. */
      hydrate: async () => {
        if (!tokens.access) {
          set({ loading: false, user: null });
          return;
        }
        try {
          const user = await api.get<CurrentUser>("/users/me");
          set({
            user,
            loading: false,
            // The server is the source of truth for preferences, so they follow the
            // account between devices rather than living only in localStorage.
            theme: user.theme,
            locale: user.locale,
            accentHue: user.accent_hue,
          });
          get().applyAppearance();
          realtime.connect();
          realtime.subscribe(topicFor.user(user.id));
        } catch {
          tokens.clear();
          set({ user: null, loading: false });
        }
      },

      signIn: async (identifier, password) => {
        const response = await api.post<{
          mfa_required: boolean;
          mfa_token: string | null;
          tokens: { access_token: string; refresh_token: string } | null;
        }>("/auth/login", { identifier, password }, { retryOnUnauthorized: false });

        if (response.mfa_required && response.mfa_token) {
          return { mfaToken: response.mfa_token };
        }
        if (response.tokens) {
          tokens.set(response.tokens.access_token, response.tokens.refresh_token);
          await get().hydrate();
        }
        return {};
      },

      completeMfa: async (mfaToken, code) => {
        const response = await api.post<{
          tokens: { access_token: string; refresh_token: string } | null;
        }>("/auth/login/mfa", { mfa_token: mfaToken, code }, { retryOnUnauthorized: false });
        if (response.tokens) {
          tokens.set(response.tokens.access_token, response.tokens.refresh_token);
          await get().hydrate();
        }
      },

      signOut: async () => {
        try {
          await api.post("/auth/logout");
        } catch {
          // Sign-out must succeed locally even if the network call fails — otherwise a
          // user on a bad connection cannot get out of their own account.
        }
        tokens.clear();
        realtime.disconnect();
        set({ user: null, unreadChats: 0 });
      },

      setTheme: (theme) => {
        set({ theme });
        get().applyAppearance();
        if (get().user) void api.patch("/users/me", { theme }).catch(() => {});
      },

      setLocale: (locale) => {
        set({ locale });
        get().applyAppearance();
        if (get().user) void api.patch("/users/me", { locale }).catch(() => {});
      },

      setAccentHue: (accentHue) => {
        set({ accentHue });
        get().applyAppearance();
        if (get().user) void api.patch("/users/me", { accent_hue: accentHue }).catch(() => {});
      },

      setUnreadChats: (unreadChats) => set({ unreadChats }),

      /**
       * The server is authoritative: it clamps, normalises and may reject fields, so the
       * store takes its state from the response rather than from what we asked for.
       */
      patchProfile: async (changes) => {
        const updated = await api.patch<CurrentUser>("/users/me", changes);
        set({
          user: updated,
          theme: updated.theme,
          locale: updated.locale,
          accentHue: updated.accent_hue,
        });
        get().applyAppearance();
        return updated;
      },

      /**
       * Write appearance to the document. CSS does the rest.
       *
       * `data-theme` is only set for an explicit choice; "system" removes it so the
       * `prefers-color-scheme` media query takes over and follows the OS live.
       */
      applyAppearance: () => {
        if (typeof document === "undefined") return;
        const { theme, locale, accentHue } = get();
        const root = document.documentElement;

        if (theme === "system") root.removeAttribute("data-theme");
        else root.setAttribute("data-theme", theme);

        root.setAttribute("lang", locale);
        root.setAttribute("dir", dir(locale));
        root.style.setProperty("--accent-h", String(accentHue));
      },
    }),
    {
      name: "astra.session",
      // Only preferences are persisted. Tokens live in their own keys and the user
      // object is always re-fetched, so a stale cached profile can never be shown.
      partialize: (state) => ({
        theme: state.theme,
        locale: state.locale,
        accentHue: state.accentHue,
      }),
    },
  ),
);

/* ------------------------------------------------------------------ composer draft */
interface DraftState {
  drafts: Record<string, string>;
  setDraft: (chatId: string, text: string) => void;
  clearDraft: (chatId: string) => void;
}

/**
 * Local mirror of the cloud draft. Typing writes here on every keystroke (cheap) and
 * syncs to the server on a debounce (see `useChatDraft`) — a request per keystroke
 * would be absurd, and losing a draft on refresh would be worse.
 */
export const useDrafts = create<DraftState>()(
  persist(
    (set) => ({
      drafts: {},
      setDraft: (chatId, text) =>
        set((state) => ({ drafts: { ...state.drafts, [chatId]: text } })),
      clearDraft: (chatId) =>
        set((state) => {
          const next = { ...state.drafts };
          delete next[chatId];
          return { drafts: next };
        }),
    }),
    { name: "astra.drafts" },
  ),
);
