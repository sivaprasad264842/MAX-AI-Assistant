// Realistic MAX device journey for k6. Run against bench/load_server.py, never against your real MAX.
//   k6 run -e BASE=http://127.0.0.1:8799 -e TOKENS=<path to tokens.json> -e VUS=500 -e DUR=2m bench/k6_journey.js
import http from "k6/http";
import { check, sleep } from "k6";
import { WebSocket } from "k6/websockets";
import { Counter, Trend, Rate } from "k6/metrics";

const BASE = __ENV.BASE || "http://127.0.0.1:8799";
const TOKENS = JSON.parse(open(__ENV.TOKENS));
const chatLatency = new Trend("chat_turn_ms", true);
const wsReady = new Trend("ws_ready_ms", true);
const wsErrors = new Counter("ws_errors");
const chatOk = new Rate("chat_ok");

export const options = {
  scenarios: {
    // Devices connect over RAMP (default 30s), then stay for DUR. Peak = VUS concurrently connected devices.
    devices: {
      executor: "ramping-vus", startVUs: 0, gracefulRampDown: "45s",
      stages: [{ duration: __ENV.RAMP || "30s", target: +(__ENV.VUS || 100) },
               { duration: __ENV.DUR || "1m", target: +(__ENV.VUS || 100) }],
    },
  },
  thresholds: {
    "http_req_duration{kind:api}": ["p(95)<500", "p(99)<1000"],
    http_req_failed: ["rate<0.001"],
    ws_errors: ["count<1"],
  },
  summaryTrendStats: ["avg", "med", "p(95)", "p(99)", "max"],
};

export default function () {
  const tok = TOKENS[__VU % TOKENS.length];
  const auth = { headers: { Authorization: `Bearer ${tok}` }, tags: { kind: "api" } };

  if (__ITER === 0) { // first visit: app shell (the service worker caches it afterwards)
    const shell = http.batch(["/", "/app.js", "/styles.css", "/md.js", "/audio.js"].map(
      (p) => ["GET", BASE + p, null, { tags: { kind: "static" } }]));
    check(shell, { "shell 200": (rs) => rs.every((r) => r.status === 200) });
  }
  const rs = http.batch([
    ["GET", `${BASE}/api/me`, null, auth],
    ["GET", `${BASE}/api/conversations`, null, auth],
    ["GET", `${BASE}/api/images/options`, null, auth],
    ["GET", `${BASE}/api/gallery`, null, auth],
    ["GET", `${BASE}/api/memory`, null, auth],
  ]);
  check(rs, { "api 200": (all) => all.every((r) => r.status === 200) });

  // Think time BEFORE opening the socket: sleep() blocks this VU's event loop, so it must not run while
  // the socket's handlers are waiting (that would add the sleep to every measured latency).
  sleep(1 + Math.random() * 2);
  const wantChat = Math.random() < 0.3;
  const holdMs = 20000 + Math.random() * 20000;
  const t0 = Date.now();
  const ws = new WebSocket(`${BASE.replace("http", "ws")}/ws?token=${tok}`);
  let chatStart = 0;
  let pinger = null;
  ws.onerror = (e) => { wsErrors.add(1, { at: chatStart ? "chat" : "idle" }); console.warn(`ws error vu=${__VU}: ${e.error}`); };
  ws.onmessage = (e) => {
    if (typeof e.data !== "string") return; // TTS audio frames (none here)
    const m = JSON.parse(e.data);
    if (m.type === "ready") {
      wsReady.add(Date.now() - t0);
      ws.send(JSON.stringify({ type: "hello", platform: "android" }));
      const send = (m) => { if (ws.readyState === 1) ws.send(JSON.stringify(m)); };
      pinger = setInterval(() => send({ type: "ping" }), 10000);
      if (wantChat) {
        setTimeout(() => { if (ws.readyState !== 1) return; chatStart = Date.now(); send({ type: "chat", text: `load test question ${__VU}-${__ITER}` }); },
          1000 + Math.random() * 4000);
      }
      setTimeout(() => { clearInterval(pinger); ws.close(); }, holdMs);
    } else if (m.type === "assistant_end" && chatStart) {
      chatLatency.add(Date.now() - chatStart);
      chatOk.add(m.text && m.text.length > 0);
      chatStart = 0;
    }
  };
  ws.onclose = () => { if (pinger) clearInterval(pinger); if (chatStart) chatOk.add(false); };
}
