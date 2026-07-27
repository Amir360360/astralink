/**
 * k6 load test.
 *
 * Shaped around what actually happens in this app rather than a synthetic uniform load:
 * roughly 60 % feed reads, 20 % chat list, 10 % likes, 5 % search, 5 % message sends.
 * A test that hammers one endpoint tells you about that endpoint; a test with a realistic
 * mix tells you whether the *system* holds up, including cache hit rates and connection
 * pool contention.
 *
 * Thresholds are the targets from docs/PERFORMANCE.md, expressed as pass/fail so a
 * regression breaks the run instead of appearing in a graph nobody opens.
 *
 *   k6 run scripts/loadtest.js
 *   k6 run -e BASE=https://staging.example -e VUS=200 scripts/loadtest.js
 */

import http from "k6/http";
import ws from "k6/ws";
import { check, group, sleep } from "k6";
import { Rate, Trend } from "k6/metrics";
import { randomItem } from "https://jslib.k6.io/k6-utils/1.4.0/index.js";

const BASE = __ENV.BASE || "http://localhost:8000";
const API = `${BASE}/api/v1`;
const PASSWORD = __ENV.PASSWORD || "astra-demo-passphrase";
const USERS = (__ENV.USERS || "nadia,omid,lena,sam,parisa,kai,mira,reza,juno,ada").split(",");

const feedLatency = new Trend("feed_latency", true);
const chatListLatency = new Trend("chat_list_latency", true);
const searchLatency = new Trend("search_latency", true);
const wsConnected = new Rate("ws_connected");
const errorRate = new Rate("business_errors");

export const options = {
  scenarios: {
    // Ramping arrival rate rather than fixed VUs: it measures what the system does under
    // a given *request* rate, which is what capacity planning actually needs.
    browsing: {
      executor: "ramping-arrival-rate",
      startRate: 10,
      timeUnit: "1s",
      preAllocatedVUs: Number(__ENV.VUS || 50),
      maxVUs: Number(__ENV.MAX_VUS || 300),
      stages: [
        { target: 20, duration: "30s" }, // warm caches
        { target: 60, duration: "1m" },
        { target: 120, duration: "2m" }, // sustained
        { target: 200, duration: "1m" }, // peak
        { target: 20, duration: "30s" }, // recovery
      ],
      exec: "browse",
    },
    // A parallel, smaller socket scenario: WebSocket load behaves differently from HTTP
    // (long-lived connections, memory per socket) and hides behind an HTTP-only test.
    realtime: {
      executor: "constant-vus",
      vus: Number(__ENV.WS_VUS || 20),
      duration: "5m",
      exec: "realtime",
      startTime: "30s",
    },
  },

  thresholds: {
    // The targets from docs/PERFORMANCE.md.
    "http_req_duration{expected_response:true}": ["p(95)<200", "p(99)<500"],
    feed_latency: ["p(95)<200"],
    chat_list_latency: ["p(95)<150"],
    search_latency: ["p(95)<300"],
    http_req_failed: ["rate<0.01"],
    business_errors: ["rate<0.02"],
    ws_connected: ["rate>0.95"],
  },

  summaryTrendStats: ["avg", "min", "med", "p(90)", "p(95)", "p(99)", "max"],
};

/** Sign in once per VU iteration group and reuse the token. */
function login() {
  const username = randomItem(USERS);
  const response = http.post(
    `${API}/auth/login`,
    JSON.stringify({ identifier: username, password: PASSWORD }),
    { headers: { "Content-Type": "application/json" }, tags: { name: "auth/login" } },
  );

  if (response.status !== 200) {
    errorRate.add(1);
    return null;
  }
  errorRate.add(0);
  const body = response.json();
  return body.tokens ? body.tokens.access_token : null;
}

export function browse() {
  const token = login();
  if (!token) return;
  const headers = { Authorization: `Bearer ${token}` };

  group("feed", () => {
    const response = http.get(`${API}/feed?limit=10`, { headers, tags: { name: "feed" } });
    feedLatency.add(response.timings.duration);
    const ok = check(response, {
      "feed 200": (r) => r.status === 200,
      "feed has envelope": (r) => r.json("items") !== undefined,
    });
    errorRate.add(!ok);

    // Page two, exercising the keyset cursor. Deep pagination is where OFFSET-based
    // designs fall over, so it belongs in the test rather than only page one.
    const cursor = response.json("next_cursor");
    if (cursor) {
      const next = http.get(`${API}/feed?limit=10&cursor=${encodeURIComponent(cursor)}`, {
        headers,
        tags: { name: "feed(page2)" },
      });
      feedLatency.add(next.timings.duration);
      check(next, { "feed page 2 200": (r) => r.status === 200 });
    }

    // Report what was seen, as a real client does — it is a write on the read path.
    const items = response.json("items") || [];
    if (items.length) {
      http.post(
        `${API}/feed/seen`,
        JSON.stringify({ post_ids: items.slice(0, 5).map((p) => p.id) }),
        { headers: { ...headers, "Content-Type": "application/json" }, tags: { name: "feed/seen" } },
      );
    }

    // A like, on roughly one in ten iterations.
    if (items.length && Math.random() < 0.1) {
      const post = randomItem(items);
      const method = post.viewer.liked ? "DELETE" : "POST";
      const like = http.request(method, `${API}/likes/post/${post.id}`, null, {
        headers,
        tags: { name: "likes" },
      });
      errorRate.add(like.status !== 200);
    }
  });

  sleep(Math.random() * 2);

  group("chats", () => {
    const response = http.get(`${API}/chats?limit=20`, { headers, tags: { name: "chats" } });
    chatListLatency.add(response.timings.duration);
    errorRate.add(!check(response, { "chats 200": (r) => r.status === 200 }));

    const chats = response.json("items") || [];
    if (chats.length) {
      const chat = randomItem(chats);
      const history = http.get(`${API}/chats/${chat.id}/messages?limit=30`, {
        headers,
        tags: { name: "messages" },
      });
      check(history, { "messages 200": (r) => r.status === 200 });

      if (Math.random() < 0.25) {
        const send = http.post(
          `${API}/chats/${chat.id}/messages`,
          JSON.stringify({ text: `load test ${Date.now()}`, client_id: `k6-${__VU}-${__ITER}` }),
          { headers: { ...headers, "Content-Type": "application/json" }, tags: { name: "send" } },
        );
        errorRate.add(send.status !== 201 && send.status !== 200);
      }
    }
  });

  if (Math.random() < 0.25) {
    group("discovery", () => {
      const term = randomItem(["light", "design", "film", "nad", "photo"]);
      const search = http.get(`${API}/search?q=${term}&types=user,hashtag,post`, {
        headers,
        tags: { name: "search" },
      });
      searchLatency.add(search.timings.duration);
      check(search, { "search 200": (r) => r.status === 200 });

      http.get(`${API}/explore?limit=24`, { headers, tags: { name: "explore" } });
      http.get(`${API}/stories/tray`, { headers, tags: { name: "story-tray" } });
      http.get(`${API}/notifications?limit=20`, { headers, tags: { name: "notifications" } });
    });
  }

  sleep(Math.random() * 3 + 1);
}

export function realtime() {
  const token = login();
  if (!token) {
    wsConnected.add(false);
    return;
  }

  const url = `${BASE.replace(/^http/, "ws")}/ws?token=${encodeURIComponent(token)}`;

  const response = ws.connect(url, {}, (socket) => {
    let sawHello = false;

    socket.on("open", () => {
      // Heartbeat at the interval a real client uses.
      socket.setInterval(() => socket.send(JSON.stringify({ t: "ping" })), 25000);
    });

    socket.on("message", (raw) => {
      const frame = JSON.parse(raw);
      if (frame.t === "hello") {
        sawHello = true;
        wsConnected.add(true);
        socket.send(JSON.stringify({ t: "presence.set", d: { state: "online" } }));
      }
    });

    socket.on("error", () => wsConnected.add(false));

    // Hold the socket for a while — the interesting cost of a WebSocket is memory over
    // time, which a connect-and-drop test never measures.
    socket.setTimeout(() => {
      if (!sawHello) wsConnected.add(false);
      socket.close();
    }, 60000);
  });

  check(response, { "ws handshake 101": (r) => r && r.status === 101 });
  sleep(1);
}

export function handleSummary(data) {
  const metric = (name, stat) =>
    data.metrics[name] ? Math.round(data.metrics[name].values[stat] * 100) / 100 : "n/a";

  const lines = [
    "",
    "AstraSocial load test",
    "=====================",
    `  requests           ${data.metrics.http_reqs ? data.metrics.http_reqs.values.count : 0}`,
    `  failure rate       ${metric("http_req_failed", "rate")}`,
    `  business errors    ${metric("business_errors", "rate")}`,
    "",
    `  http p95           ${metric("http_req_duration", "p(95)")} ms`,
    `  http p99           ${metric("http_req_duration", "p(99)")} ms`,
    `  feed p95           ${metric("feed_latency", "p(95)")} ms`,
    `  chat list p95      ${metric("chat_list_latency", "p(95)")} ms`,
    `  search p95         ${metric("search_latency", "p(95)")} ms`,
    `  ws connect rate    ${metric("ws_connected", "rate")}`,
    "",
  ];

  return {
    stdout: lines.join("\n"),
    "scripts/results/loadtest.json": JSON.stringify(data, null, 2),
  };
}
