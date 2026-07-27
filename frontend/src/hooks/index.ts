"use client";

/** Shared hooks: translation, realtime subscriptions, toasts, pull-to-refresh. */

import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import {
  type MessageKey,
  formatCompact,
  formatDuration,
  formatRelative,
  formatTime,
  isRtl,
  translate,
} from "@/i18n";
import { api } from "@/lib/api";
import { project, rubberband } from "@/lib/motion";
import { type ConnectionState, type Frame, realtime, topicFor } from "@/lib/realtime";
import { useDrafts, useSession } from "@/store/session";
import type { ToastMessage } from "@/components/ui/primitives";

/* ==================================================================== i18n */
export function useT() {
  const locale = useSession((state) => state.locale);
  const timezone = useSession((state) => state.user?.timezone);

  return useMemo(
    () => ({
      locale,
      rtl: isRtl(locale),
      t: (key: MessageKey, values?: Record<string, string | number>) =>
        translate(locale, key, values),
      compact: (value: number) => formatCompact(locale, value),
      relative: (iso: string) => formatRelative(locale, iso),
      time: (iso: string) => formatTime(locale, iso, timezone),
      duration: (seconds: number) => formatDuration(locale, seconds),
    }),
    [locale, timezone],
  );
}

/* ==================================================================== realtime */
/** Subscribe to topics for the lifetime of a component. */
export function useTopics(...topics: string[]) {
  const key = topics.join("|");
  useEffect(() => {
    if (!key) return;
    const list = key.split("|");
    realtime.subscribe(...list);
    return () => realtime.unsubscribe(...list);
  }, [key]);
}

/** Handle one frame type. The handler is kept in a ref so it need not be memoised. */
export function useFrame(type: string, handler: (frame: Frame) => void) {
  const ref = useRef(handler);
  ref.current = handler;
  useEffect(() => realtime.on(type, (frame) => ref.current(frame)), [type]);
}

export function useConnectionState(): { state: ConnectionState; pending: number } {
  const [state, setState] = useState<ConnectionState>(realtime.connectionState);
  const [pending, setPending] = useState(0);

  useEffect(() => {
    const unsubscribe = realtime.onStateChange(setState);
    // The queue depth has no event, so it is sampled — once a second is plenty for a
    // banner that only appears when something is already wrong.
    const timer = window.setInterval(() => setPending(realtime.pendingCount), 1000);
    return () => {
      unsubscribe();
      window.clearInterval(timer);
    };
  }, []);

  return { state, pending };
}

/**
 * Keep the cache honest when realtime frames arrive.
 *
 * The rule: **invalidate, do not patch**. Writing a partial object from a compact
 * WebSocket frame into a cache entry shaped by a full REST response is how phantom
 * fields appear. Invalidation costs one request and is always correct.
 */
export function useRealtimeCacheSync() {
  const queryClient = useQueryClient();
  const setUnreadChats = useSession((state) => state.setUnreadChats);

  useFrame("message.new", (frame) => {
    const chatId = frame.d.chat_id as string;
    void queryClient.invalidateQueries({ queryKey: ["messages", chatId] });
    void queryClient.invalidateQueries({ queryKey: ["chats"] });
  });

  useFrame("chat.updated", () => {
    void queryClient.invalidateQueries({ queryKey: ["chats"] });
  });

  useFrame("message.read", (frame) => {
    void queryClient.invalidateQueries({ queryKey: ["messages", frame.d.chat_id as string] });
  });

  useFrame("notification.new", () => {
    void queryClient.invalidateQueries({ queryKey: ["notifications"] });
    void queryClient.invalidateQueries({ queryKey: ["unread-notifications"] });
  });

  useFrame("media.ready", () => {
    // A transcode finishing means posts holding that media can now render.
    void queryClient.invalidateQueries({ queryKey: ["feed"] });
  });

  useFrame("resync", () => {
    // The server shed frames under backpressure, so the client cannot know what it
    // missed. Refetch everything rather than guess.
    void queryClient.invalidateQueries();
  });

  useEffect(() => {
    void api
      .get<{ count: number }>("/notifications/unread-count")
      .then(() => {})
      .catch(() => {});
  }, []);

  useEffect(() => {
    void api
      .get<{ items: { unread_count: number }[] }>("/chats", { query: { limit: 100 } })
      .then((page) => setUnreadChats(page.items.reduce((sum, chat) => sum + chat.unread_count, 0)))
      .catch(() => {});
  }, [setUnreadChats]);
}

/* ==================================================================== typing */
/**
 * Typing indicator, debounced and self-expiring.
 *
 * `typing.start` fires at most every 3 s while the user is actually typing, and a
 * `typing.stop` follows 3 s after they pause. A frame per keystroke would be a
 * needless flood, and the server's 6 s TTL means a dropped `stop` still expires.
 */
export function useTypingSignal(chatId: string) {
  const lastSent = useRef(0);
  const stopTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  return useCallback(
    (isTyping: boolean) => {
      if (!isTyping) {
        realtime.send("typing.stop", { chat_id: chatId });
        return;
      }
      const now = Date.now();
      if (now - lastSent.current > 3000) {
        lastSent.current = now;
        realtime.send("typing.start", { chat_id: chatId, kind: "text" });
      }
      clearTimeout(stopTimer.current);
      stopTimer.current = setTimeout(
        () => realtime.send("typing.stop", { chat_id: chatId }),
        3000,
      );
    },
    [chatId],
  );
}

/** Who is currently typing in a chat, kept fresh by `typing` frames. */
export function useTypingUsers(chatId: string): string[] {
  const [users, setUsers] = useState<Record<string, number>>({});

  useFrame("typing", (frame) => {
    if (frame.d.chat_id !== chatId) return;
    const userId = frame.d.user_id as string;
    const until = (frame.d.until as number) ?? Date.now() + 6000;
    setUsers((current) => ({ ...current, [userId]: until }));
  });

  // Expire entries locally: a `typing.stop` can be lost, and a permanently "typing"
  // indicator is worse than none.
  useEffect(() => {
    const timer = window.setInterval(() => {
      const now = Date.now();
      setUsers((current) => {
        const next = Object.fromEntries(
          Object.entries(current).filter(([, until]) => until > now),
        );
        return Object.keys(next).length === Object.keys(current).length ? current : next;
      });
    }, 1000);
    return () => window.clearInterval(timer);
  }, []);

  return Object.keys(users);
}

/* ==================================================================== drafts */
/** Cloud draft, debounced so it survives a refresh without a request per keystroke. */
export function useChatDraft(chatId: string) {
  const draft = useDrafts((state) => state.drafts[chatId] ?? "");
  const setLocal = useDrafts((state) => state.setDraft);
  const clearLocal = useDrafts((state) => state.clearDraft);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);

  const setDraft = useCallback(
    (text: string) => {
      setLocal(chatId, text);
      clearTimeout(timer.current);
      timer.current = setTimeout(() => {
        void api.put(`/chats/${chatId}/draft`, { text }).catch(() => {});
      }, 1200);
    },
    [chatId, setLocal],
  );

  const clearDraft = useCallback(() => {
    clearTimeout(timer.current);
    clearLocal(chatId);
    void api.put(`/chats/${chatId}/draft`, { text: "" }).catch(() => {});
  }, [chatId, clearLocal]);

  return { draft, setDraft, clearDraft };
}

/* ==================================================================== toasts */
export function useToasts() {
  const [toasts, setToasts] = useState<ToastMessage[]>([]);

  const show = useCallback((text: string, tone: ToastMessage["tone"] = "neutral") => {
    const id = `t-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
    setToasts((current) => [...current, { id, text, tone }]);
    window.setTimeout(() => setToasts((current) => current.filter((toast) => toast.id !== id)), 3600);
  }, []);

  const dismiss = useCallback((id: string) => {
    setToasts((current) => current.filter((toast) => toast.id !== id));
  }, []);

  return { toasts, show, dismiss };
}

/* ==================================================================== pull to refresh */
/**
 * iOS-style pull to refresh.
 *
 * Rubber-banded so it resists progressively, and the release decision uses momentum
 * projection: a quick flick past the threshold triggers a refresh even if the finger
 * lifted early.
 */
export function usePullToRefresh(onRefresh: () => Promise<unknown>, threshold = 72) {
  const [pull, setPull] = useState(0);
  const [refreshing, setRefreshing] = useState(false);
  const startY = useRef<number | null>(null);
  const velocity = useRef(0);
  const lastY = useRef(0);
  const lastT = useRef(0);

  const onPointerDown = useCallback((event: React.PointerEvent) => {
    // Only engage at the very top; otherwise this fights normal scrolling.
    if (window.scrollY > 0) return;
    startY.current = event.clientY;
    lastY.current = event.clientY;
    lastT.current = event.timeStamp;
    velocity.current = 0;
  }, []);

  const onPointerMove = useCallback((event: React.PointerEvent) => {
    if (startY.current === null) return;
    const delta = event.clientY - startY.current;
    if (delta <= 0) {
      setPull(0);
      return;
    }
    const dt = event.timeStamp - lastT.current;
    if (dt > 0) velocity.current = ((event.clientY - lastY.current) / dt) * 1000;
    lastY.current = event.clientY;
    lastT.current = event.timeStamp;

    setPull(rubberband(delta, window.innerHeight));
  }, []);

  const onPointerUp = useCallback(async () => {
    if (startY.current === null) return;
    const projected = pull + project(velocity.current);
    startY.current = null;

    if (projected >= threshold && !refreshing) {
      setRefreshing(true);
      setPull(threshold * 0.6);
      try {
        await onRefresh();
      } finally {
        setRefreshing(false);
        setPull(0);
      }
    } else {
      setPull(0);
    }
  }, [onRefresh, pull, refreshing, threshold]);

  return {
    pull,
    refreshing,
    ready: pull >= threshold,
    handlers: { onPointerDown, onPointerMove, onPointerUp, onPointerCancel: onPointerUp },
  };
}

/* ==================================================================== misc */
/** Report visible posts to the seen-penalty endpoint, batched. */
export function useSeenReporter() {
  const pending = useRef(new Set<string>());

  useEffect(() => {
    const flush = () => {
      if (!pending.current.size) return;
      const ids = [...pending.current].slice(0, 100);
      pending.current.clear();
      void api.post("/feed/seen", { post_ids: ids }).catch(() => {});
    };
    const timer = window.setInterval(flush, 5000);
    // Flush on hide, not on unload: `beforeunload` is unreliable on mobile, where a
    // tab is frozen rather than unloaded.
    document.addEventListener("visibilitychange", flush);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", flush);
      flush();
    };
  }, []);

  return useCallback((postId: string) => {
    pending.current.add(postId);
  }, []);
}

/** IntersectionObserver-driven infinite scroll sentinel. */
export function useInfiniteSentinel(
  onIntersect: () => void,
  enabled: boolean,
): (node: HTMLElement | null) => void {
  const observer = useRef<IntersectionObserver | null>(null);
  const callback = useRef(onIntersect);
  callback.current = onIntersect;

  return useCallback(
    (node: HTMLElement | null) => {
      observer.current?.disconnect();
      if (!node || !enabled) return;
      observer.current = new IntersectionObserver(
        (entries) => {
          if (entries[0]?.isIntersecting) callback.current();
        },
        // Prefetch 600px early so the next page is usually already there by the time
        // the user reaches the bottom.
        { rootMargin: "600px" },
      );
      observer.current.observe(node);
    },
    [enabled],
  );
}

export { topicFor };
