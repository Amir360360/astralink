/**
 * WebSocket client: one socket, many topics.
 *
 * Four behaviours worth explaining, because they are what make a realtime client
 * survive real networks rather than only a developer's desk:
 *
 * **Exponential backoff with jitter.** `min(30s, 0.5s · 2^n)` ± 20 %. The jitter
 * matters more than the backoff: without it, a server restart brings every client
 * back simultaneously, which is a self-inflicted thundering herd.
 *
 * **An offline queue.** Frames sent while disconnected are buffered and replayed on
 * reconnect. Every `message.send` carries a `client_id`, and the server treats that
 * as an idempotency key — so a replay after a flaky reconnect returns the original
 * message instead of creating a duplicate. Without the key, "send, lose signal,
 * reconnect" would double-post.
 *
 * **Topic re-subscription.** Subscriptions live on the server per socket, so a new
 * socket starts with none. The client remembers its topic set and re-subscribes
 * immediately after `hello`.
 *
 * **Heartbeats.** A ping every 25 s; two missed pongs means the connection is dead
 * even though the OS has not noticed. Mobile radios drop sockets without a FIN, so
 * waiting for a TCP error can take minutes.
 */

import { API_BASE, tokens } from "./api";

export type Frame = {
  t: string;
  d: Record<string, unknown>;
  id?: string;
  ts: number;
};

type Handler = (frame: Frame) => void;
export type ConnectionState = "connecting" | "open" | "closed" | "offline";

const HEARTBEAT_MS = 25_000;
const PONG_GRACE_MS = 10_000;
const MAX_BACKOFF_MS = 30_000;
const MAX_QUEUE = 200;

function wsUrl(): string {
  const base = API_BASE.replace(/\/api\/v1\/?$/, "");
  const url = new URL(base, typeof window === "undefined" ? "http://localhost" : window.location.origin);
  url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
  url.pathname = "/ws";
  return url.toString();
}

class RealtimeClient {
  private socket: WebSocket | null = null;
  private state: ConnectionState = "closed";
  private attempt = 0;
  private topics = new Set<string>();
  private queue: string[] = [];
  private handlers = new Map<string, Set<Handler>>();
  private stateHandlers = new Set<(state: ConnectionState) => void>();
  private heartbeat?: ReturnType<typeof setInterval>;
  private pongTimer?: ReturnType<typeof setTimeout>;
  private reconnectTimer?: ReturnType<typeof setTimeout>;
  private intentionallyClosed = false;

  /* ---------------------------------------------------------------- lifecycle */
  connect(): void {
    if (typeof window === "undefined") return;
    if (this.socket && (this.socket.readyState === WebSocket.OPEN || this.socket.readyState === WebSocket.CONNECTING)) {
      return;
    }
    const token = tokens.access;
    if (!token) return;

    this.intentionallyClosed = false;
    this.setState("connecting");

    // The browser WebSocket API cannot send custom headers, so the token travels as
    // a query parameter. Mitigated by 15-minute access-token lifetimes.
    this.socket = new WebSocket(`${wsUrl()}?token=${encodeURIComponent(token)}`);

    this.socket.onopen = () => {
      this.attempt = 0;
      this.setState("open");
      this.startHeartbeat();
    };

    this.socket.onmessage = (event) => {
      let frame: Frame;
      try {
        frame = JSON.parse(event.data as string) as Frame;
      } catch {
        return;
      }

      if (frame.t === "pong") {
        clearTimeout(this.pongTimer);
        return;
      }

      if (frame.t === "hello") {
        // A fresh socket has no subscriptions; restore ours and drain the queue.
        this.resubscribe();
        this.drainQueue();
      }

      this.dispatch(frame);
    };

    this.socket.onclose = () => {
      this.stopHeartbeat();
      this.socket = null;
      if (this.intentionallyClosed) {
        this.setState("closed");
        return;
      }
      this.setState(navigator.onLine ? "connecting" : "offline");
      this.scheduleReconnect();
    };

    this.socket.onerror = () => {
      // `onclose` always follows, and that is where reconnection is handled.
    };
  }

  disconnect(): void {
    this.intentionallyClosed = true;
    clearTimeout(this.reconnectTimer);
    this.stopHeartbeat();
    this.socket?.close(1000, "client disconnect");
    this.socket = null;
    this.setState("closed");
  }

  private scheduleReconnect(): void {
    clearTimeout(this.reconnectTimer);
    // ±20 % jitter so a server restart does not bring every client back at once.
    const base = Math.min(MAX_BACKOFF_MS, 500 * 2 ** this.attempt);
    const jitter = base * (0.8 + Math.random() * 0.4);
    this.attempt += 1;
    this.reconnectTimer = setTimeout(() => this.connect(), jitter);
  }

  private startHeartbeat(): void {
    this.stopHeartbeat();
    this.heartbeat = setInterval(() => {
      if (this.socket?.readyState !== WebSocket.OPEN) return;
      this.socket.send(JSON.stringify({ t: "ping" }));
      clearTimeout(this.pongTimer);
      // No pong inside the grace window means the socket is dead regardless of what
      // readyState claims — force a reconnect rather than waiting for TCP.
      this.pongTimer = setTimeout(() => this.socket?.close(4000, "heartbeat timeout"), PONG_GRACE_MS);
    }, HEARTBEAT_MS);
  }

  private stopHeartbeat(): void {
    clearInterval(this.heartbeat);
    clearTimeout(this.pongTimer);
  }

  /* ---------------------------------------------------------------- topics */
  subscribe(...topics: string[]): void {
    const added = topics.filter((topic) => !this.topics.has(topic));
    added.forEach((topic) => this.topics.add(topic));
    if (added.length) this.send("subscribe", { topics: added });
  }

  unsubscribe(...topics: string[]): void {
    topics.forEach((topic) => this.topics.delete(topic));
    if (topics.length) this.send("unsubscribe", { topics });
  }

  private resubscribe(): void {
    if (this.topics.size) {
      this.sendNow("subscribe", { topics: [...this.topics] });
    }
  }

  /* ---------------------------------------------------------------- sending */
  send(type: string, data: Record<string, unknown> = {}, correlationId?: string): void {
    const payload = JSON.stringify({ t: type, d: data, ...(correlationId ? { id: correlationId } : {}) });
    if (this.socket?.readyState === WebSocket.OPEN) {
      this.socket.send(payload);
      return;
    }
    // Buffer, but bound the buffer: an unbounded queue turns a long offline period
    // into an out-of-memory crash, and stale typing frames are worthless anyway.
    if (this.queue.length >= MAX_QUEUE) this.queue.shift();
    this.queue.push(payload);
    this.connect();
  }

  private sendNow(type: string, data: Record<string, unknown>): void {
    if (this.socket?.readyState === WebSocket.OPEN) {
      this.socket.send(JSON.stringify({ t: type, d: data }));
    }
  }

  private drainQueue(): void {
    const pending = this.queue.splice(0, this.queue.length);
    for (const payload of pending) {
      if (this.socket?.readyState === WebSocket.OPEN) this.socket.send(payload);
      else this.queue.push(payload);
    }
  }

  /** Queued frames still waiting for a connection — drives the offline banner. */
  get pendingCount(): number {
    return this.queue.length;
  }

  /* ---------------------------------------------------------------- events */
  on(type: string, handler: Handler): () => void {
    const set = this.handlers.get(type) ?? new Set();
    set.add(handler);
    this.handlers.set(type, set);
    return () => set.delete(handler);
  }

  onStateChange(handler: (state: ConnectionState) => void): () => void {
    this.stateHandlers.add(handler);
    handler(this.state);
    return () => this.stateHandlers.delete(handler);
  }

  private dispatch(frame: Frame): void {
    this.handlers.get(frame.t)?.forEach((handler) => handler(frame));
    this.handlers.get("*")?.forEach((handler) => handler(frame));
  }

  private setState(next: ConnectionState): void {
    if (this.state === next) return;
    this.state = next;
    this.stateHandlers.forEach((handler) => handler(next));
  }

  get connectionState(): ConnectionState {
    return this.state;
  }
}

export const realtime = new RealtimeClient();

/* ------------------------------------------------------------------ browser hooks */
if (typeof window !== "undefined") {
  // Reconnect the moment connectivity returns rather than waiting out the backoff.
  window.addEventListener("online", () => realtime.connect());
  window.addEventListener("offline", () => realtime.disconnect());

  // Returning to a backgrounded tab: mobile browsers freeze timers, so the socket is
  // very likely stale even though it still looks open.
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") realtime.connect();
  });
}

/** Correlation/idempotency key for an outgoing message. */
export function clientId(): string {
  return `c-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

export const topicFor = {
  chat: (id: string) => `chat:${id}`,
  user: (id: string) => `user:${id}`,
  call: (id: string) => `call:${id}`,
  live: (id: string) => `live:${id}`,
};
