/**
 * API client.
 *
 * Three things it handles that a bare `fetch` wrapper would not:
 *
 * 1. **Silent token refresh.** A 401 triggers one refresh attempt and replays the
 *    original request. Concurrent 401s share a single in-flight refresh promise —
 *    without that, ten parallel requests would fire ten refreshes, and because
 *    refresh tokens rotate, nine of them would be rejected as *reuse* and revoke
 *    the whole session. That failure mode is subtle and catastrophic, so the
 *    de-duplication is load-bearing, not an optimisation.
 * 2. **The uniform error envelope**, surfaced as a typed `ApiError` carrying the
 *    machine-readable `code` so callers branch on behaviour, not on prose.
 * 3. **Request cancellation**, so a fast-scrolling feed does not accumulate
 *    superseded requests.
 */

export const API_BASE =
  process.env.NEXT_PUBLIC_API_BASE ?? "http://localhost:8000/api/v1";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly detail: Record<string, unknown>;
  readonly retryAfter?: number;

  constructor(
    status: number,
    code: string,
    message: string,
    detail: Record<string, unknown> = {},
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.detail = detail;
    const retry = detail.retry_after;
    if (typeof retry === "number") this.retryAfter = retry;
  }

  /** True for errors a retry could plausibly fix. */
  get isTransient(): boolean {
    return this.status >= 500 || this.status === 429;
  }
}

/* ------------------------------------------------------------------ tokens */
const ACCESS_KEY = "astra.access";
const REFRESH_KEY = "astra.refresh";

export const tokens = {
  get access(): string | null {
    if (typeof window === "undefined") return null;
    return window.localStorage.getItem(ACCESS_KEY);
  },
  get refresh(): string | null {
    if (typeof window === "undefined") return null;
    return window.localStorage.getItem(REFRESH_KEY);
  },
  set(access: string, refresh: string) {
    window.localStorage.setItem(ACCESS_KEY, access);
    window.localStorage.setItem(REFRESH_KEY, refresh);
  },
  clear() {
    window.localStorage.removeItem(ACCESS_KEY);
    window.localStorage.removeItem(REFRESH_KEY);
  },
};

/* ------------------------------------------------------------------ refresh */
let refreshInFlight: Promise<boolean> | null = null;

async function refreshAccessToken(): Promise<boolean> {
  // Every concurrent caller awaits the same promise. See the note above about why
  // parallel refreshes would trigger reuse detection and log the user out.
  if (refreshInFlight) return refreshInFlight;

  refreshInFlight = (async () => {
    const refresh = tokens.refresh;
    if (!refresh) return false;
    try {
      const response = await fetch(`${API_BASE}/auth/refresh`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh_token: refresh }),
        credentials: "include",
      });
      if (!response.ok) {
        tokens.clear();
        return false;
      }
      const body = await response.json();
      tokens.set(body.access_token, body.refresh_token);
      return true;
    } catch {
      return false;
    } finally {
      refreshInFlight = null;
    }
  })();

  return refreshInFlight;
}

/* ------------------------------------------------------------------ request */
export interface RequestOptions extends Omit<RequestInit, "body"> {
  body?: unknown;
  query?: Record<string, string | number | boolean | undefined | null>;
  /** Set false for endpoints that must not attempt a token refresh. */
  retryOnUnauthorized?: boolean;
}

function buildUrl(path: string, query?: RequestOptions["query"]): string {
  const url = new URL(
    path.startsWith("http") ? path : `${API_BASE}${path}`,
    typeof window === "undefined" ? "http://localhost" : window.location.origin,
  );
  if (query) {
    for (const [key, value] of Object.entries(query)) {
      if (value !== undefined && value !== null && value !== "") {
        url.searchParams.set(key, String(value));
      }
    }
  }
  return url.toString();
}

export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { body, query, retryOnUnauthorized = true, headers, ...rest } = options;

  const send = async (): Promise<Response> => {
    const finalHeaders = new Headers(headers);
    if (body !== undefined && !(body instanceof FormData)) {
      finalHeaders.set("Content-Type", "application/json");
    }
    const access = tokens.access;
    if (access) finalHeaders.set("Authorization", `Bearer ${access}`);

    return fetch(buildUrl(path, query), {
      ...rest,
      headers: finalHeaders,
      body:
        body === undefined
          ? undefined
          : body instanceof FormData
            ? body
            : JSON.stringify(body),
      credentials: "include",
    });
  };

  let response = await send();

  if (response.status === 401 && retryOnUnauthorized && tokens.refresh) {
    if (await refreshAccessToken()) {
      response = await send();
    }
  }

  if (response.status === 204) return undefined as T;

  const text = await response.text();
  const payload = text ? safeJson(text) : null;

  if (!response.ok) {
    const envelope = (payload as { error?: { code?: string; message?: string; detail?: Record<string, unknown> } } | null)?.error;
    throw new ApiError(
      response.status,
      envelope?.code ?? "http_error",
      envelope?.message ?? response.statusText,
      envelope?.detail ?? {},
    );
  }

  return payload as T;
}

function safeJson(text: string): unknown {
  try {
    return JSON.parse(text);
  } catch {
    return null;
  }
}

export const api = {
  get: <T>(path: string, options?: RequestOptions) =>
    request<T>(path, { ...options, method: "GET" }),
  post: <T>(path: string, body?: unknown, options?: RequestOptions) =>
    request<T>(path, { ...options, method: "POST", body }),
  patch: <T>(path: string, body?: unknown, options?: RequestOptions) =>
    request<T>(path, { ...options, method: "PATCH", body }),
  put: <T>(path: string, body?: unknown, options?: RequestOptions) =>
    request<T>(path, { ...options, method: "PUT", body }),
  /**
   * DELETE takes an optional body. Unusual, but two endpoints legitimately need one:
   * unregistering a push subscription is identified by its endpoint URL, which is far too
   * long to put in a path segment.
   */
  delete: <T>(path: string, body?: unknown, options?: RequestOptions) =>
    request<T>(path, { ...options, method: "DELETE", body }),
};

/* ------------------------------------------------------------------ pagination */
export interface CursorPage<T> {
  items: T[];
  next_cursor: string | null;
  has_more: boolean;
  total: number | null;
}

/**
 * Adapter for TanStack Query's `useInfiniteQuery`. Keyset cursors map onto it
 * exactly: `next_cursor` is the next page param, and `null` means the end.
 */
export function cursorPaginated<T>(path: string, query: RequestOptions["query"] = {}) {
  return {
    queryFn: ({ pageParam }: { pageParam?: string | null }) =>
      api.get<CursorPage<T>>(path, { query: { ...query, cursor: pageParam ?? undefined } }),
    initialPageParam: null as string | null,
    getNextPageParam: (last: CursorPage<T>) => last.next_cursor,
  };
}

/* ------------------------------------------------------------------ media upload */
/**
 * Three-step upload: intent → direct PUT to object storage → complete.
 *
 * The bytes never pass through the API. `onProgress` uses XHR rather than fetch
 * because fetch still has no upload-progress event, and a 2 GB upload with no
 * progress indicator is indistinguishable from a hang.
 */
export async function uploadMedia(
  file: File,
  options: {
    kind?: string;
    altText?: string;
    onProgress?: (fraction: number) => void;
    signal?: AbortSignal;
  } = {},
): Promise<{ media_id: string }> {
  const kind = options.kind ?? inferKind(file.type);

  const intent = await api.post<{
    media_id: string;
    upload_url: string;
    headers: Record<string, string>;
  }>("/media/upload-intent", {
    kind,
    mime_type: file.type,
    size_bytes: file.size,
    filename: file.name,
  });

  // An empty upload_url means the server deduplicated by content hash and already
  // has a processed copy — nothing to upload.
  if (intent.upload_url) {
    await putWithProgress(intent.upload_url, file, intent.headers, options.onProgress, options.signal);
  }

  await api.post(`/media/${intent.media_id}/complete`, { alt_text: options.altText ?? "" });
  return { media_id: intent.media_id };
}

function inferKind(mime: string): string {
  if (mime.startsWith("image/gif")) return "gif";
  if (mime.startsWith("image/")) return "image";
  if (mime.startsWith("video/")) return "video";
  if (mime.startsWith("audio/")) return "audio";
  return "file";
}

function putWithProgress(
  url: string,
  file: File,
  headers: Record<string, string>,
  onProgress?: (fraction: number) => void,
  signal?: AbortSignal,
): Promise<void> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("PUT", url, true);
    for (const [key, value] of Object.entries(headers)) {
      // Content-Length is set by the browser and cannot be assigned.
      if (key.toLowerCase() !== "content-length") xhr.setRequestHeader(key, value);
    }
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && onProgress) onProgress(event.loaded / event.total);
    };
    xhr.onload = () =>
      xhr.status >= 200 && xhr.status < 300
        ? resolve()
        : reject(new ApiError(xhr.status, "upload_failed", "Upload failed"));
    xhr.onerror = () => reject(new ApiError(0, "network_error", "Network error during upload"));
    xhr.onabort = () => reject(new ApiError(0, "aborted", "Upload cancelled"));
    signal?.addEventListener("abort", () => xhr.abort(), { once: true });
    xhr.send(file);
  });
}
