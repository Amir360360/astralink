"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { OfflineBanner, Toaster } from "@/components/ui/primitives";
import { TabBar } from "@/components/layout/Chrome";
import { useConnectionState, useRealtimeCacheSync, useT, useToasts } from "@/hooks";
import { useSession } from "@/store/session";

export function Providers({ children }: { children: React.ReactNode }) {
  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            // Realtime frames invalidate what changes, so aggressive polling would be
            // redundant work. A 30s stale window covers the gaps.
            staleTime: 30_000,
            gcTime: 5 * 60_000,
            retry: (failureCount, error) => {
              const status = (error as { status?: number }).status ?? 0;
              // Never retry a client error: a 403 will still be a 403 next time.
              if (status >= 400 && status < 500 && status !== 429) return false;
              return failureCount < 2;
            },
            // A refetch on every window focus is a lot of requests for little benefit
            // when the socket already pushes changes.
            refetchOnWindowFocus: false,
          },
        },
      }),
  );

  return (
    <QueryClientProvider client={queryClient}>
      <AppShell>{children}</AppShell>
    </QueryClientProvider>
  );
}

function AppShell({ children }: { children: React.ReactNode }) {
  const { t } = useT();
  const hydrate = useSession((state) => state.hydrate);
  const applyAppearance = useSession((state) => state.applyAppearance);
  const user = useSession((state) => state.user);
  const unreadChats = useSession((state) => state.unreadChats);
  const { state, pending } = useConnectionState();
  const { toasts, dismiss } = useToasts();

  useRealtimeCacheSync();

  useEffect(() => {
    applyAppearance();
    void hydrate();
  }, [applyAppearance, hydrate]);

  // Register the service worker for the offline shell and push notifications. Only in
  // production: a cached shell during development is a debugging trap.
  useEffect(() => {
    if (process.env.NODE_ENV !== "production") return;
    if (!("serviceWorker" in navigator)) return;
    void navigator.serviceWorker.register("/sw.js").catch(() => {});
  }, []);

  return (
    <>
      <OfflineBanner
        state={state}
        pending={pending}
        labels={{
          offline: t("state.offline"),
          reconnecting: t("state.reconnecting"),
          pending: t("state.pendingMessages", { count: pending }),
        }}
      />

      <main
        id="main"
        // Bottom padding clears the tab bar; without it the last post sits underneath it.
        className="mx-auto min-h-dvh w-full max-w-content bg-base pb-[calc(var(--tab-height)+var(--safe-bottom))]"
      >
        {children}
      </main>

      {user && (
        <TabBar
          labels={{
            home: t("nav.home"),
            explore: t("nav.explore"),
            reels: t("nav.reels"),
            chats: t("nav.chats"),
            profile: t("nav.profile"),
          }}
          unreadChats={unreadChats}
          avatarUrl={user.avatar_url}
        />
      )}

      <Toaster toasts={toasts} onDismiss={dismiss} />
    </>
  );
}
