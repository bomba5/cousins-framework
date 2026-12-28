// data.jsx: the API client and the formatters every view shares.
// Nothing here holds state the server could not hand back on the next
// call; seeds are empty and the overview shows what /api/host returns.

const NOW = () => Date.now();

const COUSINS_SEED = [];
const LOOPS_SEED = [];
const MEMORY_SEED = {};
const HOST_SEED = {
  host: "",
  kernel: "",
  uptime: 0,
  cpu: { load1: 0, load5: 0, load15: 0, pct: 0 },
  mem: { total: 0, used: 0, cached: 0 },
  disk: { total: 0, used: 0 },
  net: { rx: 0, tx: 0 },
};

// ============ API client (tiny, no deps) ============
// A 401 anywhere means the session is gone (the console forgets sessions
// on restart); the shell listens for this event and shows the login form.
function noteAuthRequired(r) {
  if (r && r.status === 401) {
    try { window.dispatchEvent(new CustomEvent("console-auth-required")); } catch (_e) {}
  }
}

async function apiGet(path) {
  try {
    const r = await fetch(path, { cache: "no-store" });
    noteAuthRequired(r);
    if (!r.ok) throw new Error(`${path} -> ${r.status}`);
    return await r.json();
  } catch (e) {
    console.error("apiGet failed:", path, e);
    return null;
  }
}

// POST/DELETE helper: returns { r, d } so a caller can read both the
// status and the body. Never throws on a non-2xx; the caller decides.
async function apiSend(method, path, body) {
  const opts = { method, cache: "no-store" };
  if (body !== undefined) {
    opts.headers = { "Content-Type": "application/json" };
    opts.body = JSON.stringify(body);
  }
  const r = await fetch(path, opts);
  noteAuthRequired(r);
  let d = null;
  try { d = await r.json(); } catch (_e) { d = { ok: false, error: `HTTP ${r.status}` }; }
  return { r, d };
}

async function fetchCousins() {
  const d = await apiGet("/api/cousins");
  return d?.cousins ?? [];
}
async function fetchLoops() {
  const d = await apiGet("/api/loops");
  return d?.loops ?? [];
}
// The whole loops response: rows plus the daemon status and any
// cousin.toml errors the views must show.
async function fetchLoopsFull() {
  const d = await apiGet("/api/loops");
  return d ?? { loops: [], daemon: null, errors: [] };
}
async function fetchTokens() {
  const d = await apiGet("/api/tokens");
  return d ?? { available: false, reason: "console unreachable", cousins: [] };
}
async function fetchHost() {
  return (await apiGet("/api/host")) ?? HOST_SEED;
}
async function fetchMemory() {
  const d = await apiGet("/api/memory");
  return d?.tree ?? {};
}
async function fetchAuthMe() {
  return (await apiGet("/api/auth/me")) ?? { user: null, configured: false, users: [] };
}

// ============ Format helpers ============
function fmtDuration(sec) {
  sec = Math.max(0, Math.floor(sec));
  if (sec < 60) return sec + "s";
  if (sec < 3600) return Math.floor(sec / 60) + "m " + (sec % 60) + "s";
  if (sec < 86400) return Math.floor(sec / 3600) + "h " + Math.floor((sec % 3600) / 60) + "m";
  return Math.floor(sec / 86400) + "d " + Math.floor((sec % 86400) / 3600) + "h";
}
function fmtAgo(sec) {
  sec = Math.max(0, Math.floor(sec));
  if (sec < 1) return "now";
  if (sec < 60) return sec + "s ago";
  if (sec < 3600) return Math.floor(sec / 60) + "m ago";
  if (sec < 86400) return Math.floor(sec / 3600) + "h ago";
  return Math.floor(sec / 86400) + "d ago";
}
function fmtTokens(n) {
  n = Number(n) || 0;
  if (n >= 1_000_000_000) return (n / 1_000_000_000).toFixed(2) + "B";
  if (n >= 1_000_000) return (n / 1_000_000).toFixed(2) + "M";
  if (n >= 1_000) return (n / 1_000).toFixed(1) + "k";
  return String(n);
}
function fmtPct(n) { return (isFinite(n) ? n : 0).toFixed(1) + "%"; }

// ============ The live stream ============
// A phone that slept or changed network can leave the stream open and
// silent: no error, no data, and the page shows old states until it is
// loaded again. The server sends the fleet every 15 s, so silence is the sign.
const LIVE_QUIET_MS = 40000;    // two fleet rounds missed, and some slack
const LIVE_RETURN_MS = 20000;   // back on the page: one missed is enough

// Holds GET /api/events open and hands each {kind, data} to onEvent, until
// the function it returns is called. An error waits 1 s to 15 s before the
// next try; a silent stream is replaced at once. When a replacement speaks,
// `fw-live-back` tells the page's other streams (ui.jsx useLiveBack): they
// went silent with it.
function liveEvents(onEvent) {
  let es = null, retry = null, closed = false, backoffMs = 1000, heardAt = 0, wasSilent = false;
  const drop = () => {
    const old = es;
    es = null;
    try { if (old) old.close(); } catch (_) { /* already gone */ }
  };
  const open = () => {
    retry = null;
    if (closed) return;
    heardAt = Date.now();
    let mine;
    try {
      mine = es = new EventSource("/api/events");
    } catch (e) {
      console.error("EventSource failed, no live updates:", e);
      return;
    }
    mine.onmessage = (ev) => {
      if (mine !== es) return;
      heardAt = Date.now();
      if (wasSilent) {
        wasSilent = false;
        window.dispatchEvent(new CustomEvent("fw-live-back"));
      }
      try {
        onEvent(JSON.parse(ev.data));
        backoffMs = 1000;
      } catch (_) { /* ignore parse errors */ }
    };
    mine.onerror = () => {
      if (mine !== es) return;
      // an error after a long silence: the other streams slept too
      if (Date.now() - heardAt >= LIVE_RETURN_MS) wasSilent = true;
      drop();
      retry = setTimeout(open, Math.min(backoffMs, 15000));
      backoffMs = Math.min(backoffMs * 2, 15000);
    };
  };
  const check = (limit) => {
    if (closed || retry !== null || Date.now() - heardAt < limit) return;
    wasSilent = true;
    drop();
    open();
  };
  const back = () => {
    if (closed || document.visibilityState !== "visible") return;
    if (retry !== null) {
      clearTimeout(retry);
      open();
    } else check(LIVE_RETURN_MS);
  };
  const watch = setInterval(() => check(LIVE_QUIET_MS), 5000);
  document.addEventListener("visibilitychange", back);
  window.addEventListener("pageshow", back);
  window.addEventListener("online", back);
  open();
  return () => {
    closed = true;
    clearInterval(watch);
    if (retry !== null) clearTimeout(retry);
    document.removeEventListener("visibilitychange", back);
    window.removeEventListener("pageshow", back);
    window.removeEventListener("online", back);
    drop();
  };
}

// The browser-side "seen" time an older console kept for the unread dot,
// keyed on the cousin and the chat user. The read mark lives on the
// server now (#380); the shell reads these once to move them there.
function chatSeenKey(slug, user) {
  return `console_chat_seen_${slug}_${user || "-"}`;
}

Object.assign(window, {
  COUSINS_SEED, LOOPS_SEED, MEMORY_SEED, HOST_SEED,
  fmtDuration, fmtAgo, fmtTokens, fmtPct, NOW,
  chatSeenKey, liveEvents,
  apiGet, apiSend, fetchCousins, fetchLoops, fetchLoopsFull, fetchTokens, fetchHost,
  fetchMemory, fetchAuthMe,
});
