/**
 * Service worker: offline shell, runtime caching, Web Push.
 *
 * The caching strategy is chosen per resource type, because one strategy for everything
 * is always wrong somewhere:
 *
 * · **App shell** — precached, cache-first. It changes only on deploy.
 * · **API GETs** — network-first with a cache fallback, so going offline shows the last
 *   known feed rather than an error page. Never cached for POST/PATCH/DELETE: replaying
 *   a mutation from a cache would duplicate it.
 * · **Media** — cache-first with an LRU cap. Media URLs are content-addressed and
 *   immutable, so a cached copy can never be stale.
 * · **Navigations** — network-first, falling back to the offline page.
 *
 * The version string is part of every cache name, so activating a new worker drops every
 * old cache in one step. A cache that outlives its build is how "I cleared my cache and
 * it fixed itself" bugs happen.
 */

const VERSION = "astra-v1";
const SHELL_CACHE = `${VERSION}-shell`;
const API_CACHE = `${VERSION}-api`;
const MEDIA_CACHE = `${VERSION}-media`;
const MEDIA_MAX_ENTRIES = 240;

const SHELL_ASSETS = ["/", "/offline", "/manifest.webmanifest"];

self.addEventListener("install", (event) => {
  event.waitUntil(
    (async () => {
      const cache = await caches.open(SHELL_CACHE);
      // Individually, so one missing asset does not fail the whole install.
      await Promise.allSettled(SHELL_ASSETS.map((asset) => cache.add(asset)));
      await self.skipWaiting();
    })(),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      const names = await caches.keys();
      await Promise.all(
        names.filter((name) => !name.startsWith(VERSION)).map((name) => caches.delete(name)),
      );
      // Take over open tabs immediately rather than waiting for every one to close.
      await self.clients.claim();
    })(),
  );
});

/** Bound the media cache. Without a cap, a heavy scrolling session fills the disk quota
 *  and the browser starts evicting things we actually needed. */
async function trimCache(name, maxEntries) {
  const cache = await caches.open(name);
  const keys = await cache.keys();
  if (keys.length <= maxEntries) return;
  // Oldest-first, which for a Cache is insertion order.
  await Promise.all(keys.slice(0, keys.length - maxEntries).map((key) => cache.delete(key)));
}

self.addEventListener("fetch", (event) => {
  const { request } = event;

  // Only GET is ever cached. A cached POST replay would duplicate a message or a like.
  if (request.method !== "GET") return;

  const url = new URL(request.url);
  if (url.origin !== self.location.origin && !isMedia(url)) return;

  if (request.mode === "navigate") {
    event.respondWith(networkFirstNavigation(request));
    return;
  }
  if (isMedia(url)) {
    event.respondWith(cacheFirst(request, MEDIA_CACHE, MEDIA_MAX_ENTRIES));
    return;
  }
  if (url.pathname.startsWith("/api/")) {
    event.respondWith(networkFirst(request, API_CACHE));
    return;
  }
  if (url.pathname.startsWith("/_next/static/") || url.pathname.startsWith("/fonts/")) {
    // Fingerprinted, so a cached copy is by definition correct.
    event.respondWith(cacheFirst(request, SHELL_CACHE));
  }
});

function isMedia(url) {
  return /\.(?:webp|avif|jpe?g|png|gif|mp4|webm|m3u8|ts|ogg|mp3)$/i.test(url.pathname);
}

async function networkFirstNavigation(request) {
  try {
    const response = await fetch(request);
    const cache = await caches.open(SHELL_CACHE);
    cache.put(request, response.clone());
    return response;
  } catch {
    const cached = await caches.match(request);
    return cached ?? (await caches.match("/offline")) ?? Response.error();
  }
}

async function networkFirst(request, cacheName) {
  try {
    const response = await fetch(request);
    if (response.ok) {
      const cache = await caches.open(cacheName);
      cache.put(request, response.clone());
    }
    return response;
  } catch {
    const cached = await caches.match(request);
    if (cached) {
      // Tell the client this is stale so it can show the offline banner honestly rather
      // than presenting old data as current.
      const headers = new Headers(cached.headers);
      headers.set("X-Astra-Stale", "1");
      return new Response(cached.body, { status: cached.status, headers });
    }
    return Response.error();
  }
}

async function cacheFirst(request, cacheName, maxEntries) {
  const cached = await caches.match(request);
  if (cached) return cached;
  try {
    const response = await fetch(request);
    if (response.ok || response.type === "opaque") {
      const cache = await caches.open(cacheName);
      await cache.put(request, response.clone());
      if (maxEntries) void trimCache(cacheName, maxEntries);
    }
    return response;
  } catch {
    return Response.error();
  }
}

/* ------------------------------------------------------------------ Web Push */
self.addEventListener("push", (event) => {
  if (!event.data) return;
  let payload;
  try {
    payload = event.data.json();
  } catch {
    payload = { title: "AstraSocial", body: event.data.text() };
  }

  event.waitUntil(
    self.registration.showNotification(payload.title ?? "AstraSocial", {
      body: payload.body ?? "",
      icon: "/icons/icon-192.png",
      badge: "/icons/badge-72.png",
      // A tag collapses repeat notifications about the same thing into one, instead of
      // stacking twelve "someone liked your photo" alerts.
      tag: payload.kind ?? "general",
      renotify: false,
      data: { url: payload.url ?? "/" },
    }),
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const target = event.notification.data?.url ?? "/";

  event.waitUntil(
    (async () => {
      const clients = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
      // Reuse an open tab if there is one — opening a fifth tab is not what the user wanted.
      for (const client of clients) {
        if ("focus" in client) {
          await client.focus();
          if ("navigate" in client) await client.navigate(target);
          return;
        }
      }
      await self.clients.openWindow(target);
    })(),
  );
});
