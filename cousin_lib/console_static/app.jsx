// Main app shell + routing
const { useState: useStateApp, useEffect: useEffectApp } = React;

const NAV = [
  { id: "overview", label: "Overview", icon: I.host,    kbd: "1" },
  { id: "cousins",  label: "Staff",    icon: I.cousins, kbd: "2" },
  { id: "jobs",     label: "Jobs",     icon: I.list,    kbd: "3" },
  { id: "memory",   label: "Memory",   icon: I.memory,  kbd: "4" },
  { id: "tokens",   label: "Tokens",   icon: I.tokens,  kbd: "6" },
  { id: "tracker",  label: "Tracker",  icon: I.tracker, kbd: "7" },
  { id: "meetings", label: "Meetings", icon: I.meetings, kbd: "8" },
];

// Views that are System tabs now (Decisions since 4.27.0, the others since
// 3.57.0): an old ?view= address opens the tab, and their shortcuts still work. Their ids stay reserved
// (ui.jsx), so no package takes them.
const SYSTEM_TAB_OF = { loops: "loops", settings: "settings", accounts: "accounts",
                        decisions: "decisions" };
const SYSTEM_TAB_KEYS = { "5": "loops", "0": "settings" };

// The view a page load opens: ?view=, else Overview. An old address for a
// view that is a System tab now is rewritten to it in place.
function startView() {
  const p = new URLSearchParams(window.location.search);
  const asked = p.get("view") || "overview";
  const tab = SYSTEM_TAB_OF[asked];
  if (!tab) return asked;
  p.set("view", "system");
  p.set("tab", tab);
  window.history.replaceState(window.history.state, "", window.location.pathname + "?" + p + window.location.hash);
  return "system";
}

// Open one of System's tabs: in the address for a System view that mounts
// now, and as an event for one already open.
function openSystemTab(tab, setView) {
  const p = new URLSearchParams(window.location.search);
  p.set("tab", tab);
  window.history.replaceState(window.history.state, "", window.location.pathname + "?" + p + window.location.hash);
  window.dispatchEvent(new CustomEvent("fw-system-tab", { detail: tab }));
  setView("system");
}

// The NAV a package adds to: the built-in entries, then the views the
// package files registered through ui.jsx's registerView (index.html's
// package block). A package never edits this list.
function navEntries() {
  const extra = (window.registeredViews ? registeredViews() : [])
    .map(v => ({ id: v.id, label: v.label, icon: v.icon || I.list, kbd: v.kbd || "" }));
  return NAV.concat(extra);
}

// The sidebar's groups are the teams of the staff register (staff.jsx,
// docs/staff.md): a change here shows on the Staff page and the other way
// round. Which of them are folded is this user's own preference
// (/api/prefs/sidebar), the same in every browser. Local storage under
// this key is a cache for the first paint, and holds what a browser had
// before the server kept it.
const SIDEBAR_KEY = "console_sidebar_v1";
// Set once this browser's old read marks went to the server (#380).
const READ_MOVED_KEY = "console_chat_read_moved";
const DEFAULT_GROUPS = [{ id: "sessions", name: "Sessions", collapsed: false }];

function loadSidebar() {
  try {
    const raw = JSON.parse(localStorage.getItem(SIDEBAR_KEY) || "null");
    if (raw && Array.isArray(raw.groups) && raw.groups.length) return raw;
  } catch (_e) { /* private mode / bad JSON: start fresh */ }
  return { groups: DEFAULT_GROUPS.slice(), assignments: {} };
}

function SidebarGroups({ cousins, activeCousin, view, showHidden, unread, onPick }) {
  const [config, setConfig] = React.useState(loadSidebar);
  const [contextMenu, setContextMenu] = React.useState(null);
  const [groupMenu, setGroupMenu] = React.useState(null); // {gid, x, y}
  const [draggingSlug, setDraggingSlug] = React.useState(null);
  const [draggingGroup, setDraggingGroup] = React.useState(null);

  const cache = (value) => {
    try { localStorage.setItem(SIDEBAR_KEY, JSON.stringify(value)); } catch (_e) {}
  };
  const save = (value) => apiSend("POST", "/api/prefs/sidebar", { sidebar: value })
    .catch(e => console.error("sidebar save failed:", e));

  // This user's own copy from the server; refetched when the page comes
  // back to the foreground, so a change made on another device shows up.
  // With none there yet, what this browser had is uploaded once. `pulled`
  // says it answered: the groups an older console kept are in it.
  const staff = useStaff();
  const [pulled, setPulled] = React.useState(false);
  React.useEffect(() => {
    let alive = true;
    const pull = async () => {
      const d = await apiGet("/api/prefs/sidebar");
      if (!alive || !d) return;
      const remote = d.sidebar;
      if (remote && Array.isArray(remote.groups) && remote.groups.length) {
        setConfig(remote);
        cache(remote);
      } else {
        const local = loadSidebar();
        const custom = local.groups.length > 1 || Object.keys(local.assignments || {}).length
          || local.groups[0].name !== DEFAULT_GROUPS[0].name;
        if (custom) save(local);
      }
      setPulled(true);
    };
    pull();
    const onVisible = () => { if (document.visibilityState === "visible") pull(); };
    document.addEventListener("visibilitychange", onVisible);
    return () => { alive = false; document.removeEventListener("visibilitychange", onVisible); };
  }, []);

  // Once per install: the groups this user made before the teams were
  // shared become the teams (the server refuses a second time).
  const adoptable = pulled && staff && !staff.adopted && !staff.catalog.teams.length
    && config.groups.some(g => g.id !== NO_TEAM);
  React.useEffect(() => {
    if (adoptable) staffWrite("POST", "adopt-groups", { sidebar: config })
      .then(refused => { if (refused) console.error("the groups were not taken over:", refused); });
  }, [adoptable]);

  // The teams once the register answered; until then what was last shown.
  const folded = Object.fromEntries((config.groups || []).map(g => [g.id, g.collapsed]));
  const groups = staff && !adoptable ? staffGroups(staff, folded) : (config.groups.length ? config.groups : DEFAULT_GROUPS);
  const assignments = staff && !adoptable ? staffAssignments(staff) : (config.assignments || {});
  React.useEffect(() => { if (staff && pulled && !adoptable) cache({ groups, assignments }); }, [staff, pulled, adoptable]);
  const change = async (method, path, body) => {
    const refused = await staffWrite(method, path, body);
    if (refused) window.alert("not changed: " + refused);
    return !refused;
  };

  // Workers (type=worker) have no chat server, so they get no row in the chat
  // sidebar. They are still listed in the Cousins view with a worker badge.
  const visible = (cousins || []).filter(c => (showHidden || !c.hidden) && c.type !== "worker");
  const groupOf = (slug) => assignments[slug] || "sessions";
  const cousinsByGroup = {};
  for (const g of groups) cousinsByGroup[g.id] = [];
  for (const c of visible) {
    const gid = cousinsByGroup[groupOf(c.slug)] !== undefined ? groupOf(c.slug) : groups[0].id;
    cousinsByGroup[gid].push(c);
  }
  if (staff) for (const g of groups) cousinsByGroup[g.id] = byRank(staff, cousinsByGroup[g.id]);

  const setCollapsed = (gid, collapsed) => {
    const next = { groups: groups.map(g => ({ id: g.id, name: g.name, collapsed: g.id === gid ? collapsed : !!g.collapsed })), assignments };
    setConfig(next);
    cache(next);
    save(next);
  };

  const moveTo = (slug, gid) => {
    setContextMenu(null);
    return change("POST", `people/${slug}`, { team: gid === NO_TEAM ? null : gid });
  };

  const newGroupAndMove = async (slug) => {
    const name = (window.prompt("new team name:") || "").trim();
    setContextMenu(null);
    if (!name) return;
    const same = groups.find(g => g.name.toLowerCase() === name.toLowerCase());
    if (same) { moveTo(slug, same.id); return; }
    const { r, d } = await apiSend("POST", "/api/staff/catalog/team", { name });
    if (!r.ok || !d.ok) { window.alert("not made: " + (d.error || `HTTP ${r.status}`)); return; }
    moveTo(slug, d.id);
  };

  const deleteGroup = (gid) => {
    if (gid === NO_TEAM) return;
    if (!window.confirm("delete this team? its cousins move to Sessions.")) return;
    change("DELETE", `catalog/team/${encodeURIComponent(gid)}`);
  };

  // Sessions stays first: it is nobody's team, only the rest.
  const reorderGroup = (fromId, toId) => {
    const ids = groups.map(g => g.id).filter(id => id !== NO_TEAM);
    if (fromId === toId || !ids.includes(fromId)) return;
    const at = Math.max(0, ids.indexOf(toId));
    ids.splice(ids.indexOf(fromId), 1);
    ids.splice(at, 0, fromId);
    change("POST", "order/team", { ids });
  };

  const renameGroup = (gid) => {
    const cur = groups.find(g => g.id === gid);
    if (!cur) return;
    const name = (window.prompt("rename team:", cur.name) || "").trim();
    if (name && name !== cur.name) change("POST", `catalog/team/${encodeURIComponent(gid)}`, { name });
  };

  React.useEffect(() => {
    if (!contextMenu && !groupMenu) return;
    const close = () => { setContextMenu(null); setGroupMenu(null); };
    const onKey = (e) => { if (e.key === "Escape") close(); };
    document.addEventListener("click", close);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("click", close);
      document.removeEventListener("keydown", onKey);
    };
  }, [contextMenu, groupMenu]);

  const renderCousin = (c) => {
    const stopped = c.status !== "running";
    // The replies since this user last had the chat on screen, counted
    // on the server (GET /api/chat/unread); none while it is open here.
    const viewing = activeCousin === c.slug && view === "chat";
    const n = viewing ? 0 : ((unread || {})[c.slug] || 0);
    // its open decisions wait in its chat, whatever else it is doing
    const asks = c.decisions_open || 0;
    return (
      <div
        key={c.slug}
        className={`navitem ${activeCousin === c.slug && view === "chat" ? "active" : ""} ${stopped ? "off" : ""}`}
        draggable
        onDragStart={(e) => { setDraggingSlug(c.slug); e.dataTransfer.effectAllowed = "move"; }}
        onDragEnd={() => setDraggingSlug(null)}
        onContextMenu={(e) => { e.preventDefault(); setContextMenu({ slug: c.slug, x: e.clientX, y: e.clientY }); }}
        onClick={() => onPick(c.slug)}
        title={(stopped ? `@${c.slug} is stopped: open its chat to read it or start it` : `open chat with @${c.slug}`) + (n ? ` (${n} unread)` : "") + " (right-click to move)"}
        style={(stopped || c.hidden) ? { opacity: stopped ? 0.5 : 0.7, cursor: "grab" } : { cursor: "grab" }}
      >
        <CousinLed c={c} />
        <span style={{ fontWeight: n ? 600 : 400 }}>{(c.name || c.slug).toLowerCase()}</span>
        <GradeSign grade={staffEntry(staff, "grades", staffPerson(staff, c.slug).grade)} size={11} />
        {n > 0 && (
          <span className="unread-count" title={`${n} unread repl${n === 1 ? "y" : "ies"}`}>
            {n > 9 ? "9+" : n}
          </span>
        )}
        {asks > 0 && (
          <span className="asks-count" title={`${asks} open decision${asks === 1 ? "" : "s"}: answer in the chat`}>? {asks}</span>
        )}
        {c.hidden && <span className="badge" title="hidden (revealed by Settings: show hidden)" style={{ background: "oklch(from var(--fg-3) l c h / 0.25)" }}>hidden</span>}
      </div>
    );
  };

  return (
    <>
      {groups.map(g => {
        const list = cousinsByGroup[g.id] || [];
        // a closed group still says that somebody in it waits on an answer
        const asks = g.collapsed ? list.reduce((n, c) => n + (c.decisions_open || 0), 0) : 0;
        return (
          <React.Fragment key={g.id}>
            <div
              draggable={g.id !== NO_TEAM}
              onDragStart={(e) => { setDraggingGroup(g.id); e.dataTransfer.effectAllowed = "move"; }}
              onDragEnd={() => setDraggingGroup(null)}
              onDragOver={(e) => { if (draggingSlug || (draggingGroup && draggingGroup !== g.id)) e.preventDefault(); }}
              onDrop={(e) => {
                e.preventDefault();
                if (draggingSlug) moveTo(draggingSlug, g.id);
                else if (draggingGroup && draggingGroup !== g.id) reorderGroup(draggingGroup, g.id);
                setDraggingSlug(null);
                setDraggingGroup(null);
              }}
              className="section-label"
              style={{
                marginTop: 16, display: "flex", alignItems: "center", gap: 6,
                cursor: g.id === NO_TEAM ? "pointer" : "grab", userSelect: "none",
                opacity: draggingGroup === g.id ? 0.4 : 1,
              }}
              onClick={() => setCollapsed(g.id, !g.collapsed)}
              onContextMenu={(e) => {
                e.preventDefault();
                if (g.id === "sessions") return;
                setGroupMenu({ gid: g.id, x: e.clientX, y: e.clientY });
              }}
              title={g.id === NO_TEAM ? "click to collapse, drop a cousin to take them off their team" : "click to collapse, drag to reorder, right-click for rename/delete, drop a cousin to move them here"}>
              <span style={{ fontFamily: "var(--mono)", fontSize: 9 }}>{g.collapsed ? "▸" : "▾"}</span>
              <span>{g.name.toLowerCase()}</span>
              {asks > 0 && <span className="asks-count" title={`${asks} open decision${asks === 1 ? "" : "s"} in this team`}>? {asks}</span>}
              {list.length > 0 && <span style={{ marginLeft: "auto", color: "var(--fg-3)", fontFamily: "var(--mono)", fontSize: 10 }}>{list.length}</span>}
            </div>
            {!g.collapsed && list.map(renderCousin)}
          </React.Fragment>
        );
      })}
      {groupMenu && (
        <div
          onClick={(e) => e.stopPropagation()}
          style={{
            position: "fixed", left: groupMenu.x, top: groupMenu.y,
            background: "var(--bg-1)", border: "1px solid var(--line)",
            borderRadius: 10, padding: 6, zIndex: 9000,
            boxShadow: "0 4px 16px rgba(0,0,0,0.4)",
            display: "flex", flexDirection: "column", gap: 2, minWidth: 160,
          }}>
          <div style={{ fontSize: 10, color: "var(--fg-3)", padding: "2px 8px", fontFamily: "var(--mono)" }}>
            team: {(groups.find(g => g.id === groupMenu.gid) || {}).name}
          </div>
          <button className="btn ghost"
                  onClick={() => { renameGroup(groupMenu.gid); setGroupMenu(null); }}
                  style={{ fontSize: 12, padding: "4px 10px", textAlign: "left" }}>
            rename...
          </button>
          <button className="btn ghost"
                  onClick={() => { deleteGroup(groupMenu.gid); setGroupMenu(null); }}
                  style={{ fontSize: 12, padding: "4px 10px", textAlign: "left", color: "var(--err, #ef4444)" }}>
            delete (cousins move to Sessions)
          </button>
        </div>
      )}
      {contextMenu && (
        <div
          onClick={(e) => e.stopPropagation()}
          style={{
            position: "fixed", left: contextMenu.x, top: contextMenu.y,
            background: "var(--bg-1)", border: "1px solid var(--line)",
            borderRadius: 10, padding: 6, zIndex: 9000,
            boxShadow: "0 4px 16px rgba(0,0,0,0.4)",
            display: "flex", flexDirection: "column", gap: 2, minWidth: 180,
          }}>
          <div style={{ fontSize: 10, color: "var(--fg-3)", padding: "2px 8px", fontFamily: "var(--mono)" }}>
            move @{contextMenu.slug} to:
          </div>
          {groups.map(g => (
            <button key={g.id} className="btn ghost"
                    onClick={() => moveTo(contextMenu.slug, g.id)}
                    style={{
                      fontSize: 12, padding: "4px 10px", textAlign: "left",
                      background: groupOf(contextMenu.slug) === g.id ? "var(--bg-0)" : "transparent",
                    }}>
              {groupOf(contextMenu.slug) === g.id ? "● " : "  "}{g.name}
            </button>
          ))}
          <div style={{ borderTop: "1px solid var(--line)", margin: "4px 0" }} />
          <button className="btn ghost"
                  onClick={() => newGroupAndMove(contextMenu.slug)}
                  style={{ fontSize: 12, padding: "4px 10px", textAlign: "left", color: "var(--accent)" }}>
            + new team...
          </button>
        </div>
      )}
    </>
  );
}

// The login form, shown when the users file is configured and the
// browser holds no session (docs/reference/console-api.md, "The auth model").
function LoginScreen({ onLogin }) {
  const [user, setUser] = React.useState("");
  const [password, setPassword] = React.useState("");
  const [busy, setBusy] = React.useState(false);
  const [err, setErr] = React.useState(null);
  const submit = async (e) => {
    if (e) e.preventDefault();
    if (!user.trim() || !password || busy) return;
    setBusy(true); setErr(null);
    try {
      const { r, d } = await apiSend("POST", "/api/auth/login", { user: user.trim(), password });
      if (!r.ok || !d.ok) throw new Error(d.error || `HTTP ${r.status}`);
      onLogin(d.user);
    } catch (e2) {
      setErr(String(e2.message || e2));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="login-screen" style={{ minHeight: "100vh", display: "flex", alignItems: "center", justifyContent: "center", background: "var(--bg-0)" }}>
      <form className="panel" onSubmit={submit} style={{ width: "min(360px, 92vw)", paddingTop: 22 }}>
        <img className="login-mark" src="favicon.svg" alt="" aria-hidden="true" />
        <div className="panel-hdr"><span className="title">console login</span></div>
        <div className="panel-body" style={{ display: "flex", flexDirection: "column", gap: 10, padding: 18 }}>
          <label style={{ display: "flex", flexDirection: "column", gap: 4, fontSize: 11, color: "var(--fg-3)" }}>
            user
            <input className="txt" autoFocus value={user} onChange={e => setUser(e.target.value)} autoComplete="username" />
          </label>
          <label style={{ display: "flex", flexDirection: "column", gap: 4, fontSize: 11, color: "var(--fg-3)" }}>
            password
            <input className="txt" type="password" value={password} onChange={e => setPassword(e.target.value)} autoComplete="current-password" />
          </label>
          {err && <div style={{ color: "var(--red)", fontSize: 11, fontFamily: "var(--mono)" }}>{err}</div>}
          <div style={{ display: "flex", justifyContent: "flex-end" }}>
            <button className="btn primary" type="submit" disabled={busy || !user.trim() || !password}>
              {busy ? "..." : "log in"}
            </button>
          </div>
          <div style={{ fontSize: 10, color: "var(--fg-3)", fontFamily: "var(--mono)" }}>
            users are provisioned with <code>cousin-console adduser &lt;name&gt;</code>
          </div>
        </div>
      </form>
    </div>
  );
}

// The topbar's health indicator: GET /api/health (cousin_lib/health.py),
// polled. Nothing failing shows nothing; otherwise a red count that opens
// the list of failing components (key, consecutive failures, since when,
// the last error) and supervisor children that are not running.
const HEALTH_POLL_MS = 30000;

function healthWhen(ts) {
  if (!ts) return "-";
  return new Date(ts * 1000).toLocaleString([], { month: "short", day: "numeric",
    hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function HealthBadge() {
  const [h, setH] = useStateApp(null);
  const [open, setOpen] = useStateApp(false);
  useEffectApp(() => {
    let cancelled = false;
    const load = () => apiGet("/api/health").then(d => { if (!cancelled && d) setH(d); });
    load();
    const id = setInterval(load, HEALTH_POLL_MS);
    return () => { cancelled = true; clearInterval(id); };
  }, []);
  if (!h || !h.failing_count) return null;
  const children = (h.supervisor && h.supervisor.failing) || [];
  return (
    <span className="health-badge" data-health-badge>
      <button className="btn ghost health-count" onClick={() => setOpen(v => !v)}
              title={`${h.failing_count} failing (cousin-health)`}>
        <span className="led red" /> {h.failing_count} failing
      </button>
      {open && (
        <div className="health-list" data-health-list>
          {h.failing.map(r => (
            <div key={r.key} className="health-row">
              <b>{r.key}</b> {r.fails}x since {healthWhen(r.since)}
              {r.quiet ? ` (not seen since ${healthWhen(r.seen)})` : ""}
              {r.error && <div className="health-error">{r.error}</div>}
            </div>
          ))}
          {children.map(c => (
            <div key={c.name} className="health-row">
              <b>{c.name}</b> {c.state} since {c.since || "-"}
              {c.reason && <div className="health-error">{c.reason}</div>}
            </div>
          ))}
        </div>
      )}
    </span>
  );
}

function App() {
  // Query-param overrides for deep links and embedding:
  //   ?view=chat            land on the chat view, not overview
  //   ?cousin=<slug>        set the active cousin
  //   ?user=<name>          the chat view fetches this user's thread
  //   ?embed=1              hide the chrome (sidebar + topbar), chat fills the viewport
  //   ?meeting=<id>         with ?view=meetings, open that meeting's thread
  const urlParams = typeof window !== "undefined"
    ? new URLSearchParams(window.location.search) : new URLSearchParams();
  const initialCousin = urlParams.get("cousin") || "";
  const embedUser = urlParams.get("user") || "";
  const embedMode = urlParams.get("embed") === "1";
  const initialMeeting = urlParams.get("meeting") || "";

  // The release this console runs (GET /api/version, public): shown dim
  // beside the brand. Read at console start, so a bumped or pulled
  // checkout that was not restarted still shows the old value.
  const [build, setBuild] = React.useState(null);
  React.useEffect(() => {
    apiGet("/api/version").then(d => { if (d && d.version) setBuild(d); });
  }, []);

  // Auth: null until /api/auth/me answers; then {user, configured, users}.
  const [auth, setAuth] = useStateApp(null);
  useEffectApp(() => {
    let cancelled = false;
    fetchAuthMe().then(me => { if (!cancelled) setAuth(me); });
    const onRequired = () => setAuth(a => a ? { ...a, user: null, configured: true } : a);
    window.addEventListener("console-auth-required", onRequired);
    return () => { cancelled = true; window.removeEventListener("console-auth-required", onRequired); };
  }, []);
  const needLogin = !!(auth && auth.configured && !auth.user);
  const sessionUser = (auth && auth.user) || "";

  // Embed mode: mark the body; ChatView (embed prop) pins the
  // body.chat-fullscreen class that hides the chrome. Setting it here
  // too would lose to ChatView's own effect, which runs after it
  // (ChatView mounts in a later commit than App).
  useEffectApp(() => {
    if (!embedMode) return;
    document.body.classList.add("chat-embed");
    return () => document.body.classList.remove("chat-embed");
  }, [embedMode]);

  // A page load lands on ?view= (else Overview); the effect below keeps
  // the address in step with what you pick.
  const [view, setView] = useStateApp(startView);
  const [cousins, setCousins] = useStateApp([]);
  const [loops, setLoops] = useStateApp([]);
  const [activeCousin, setActiveCousin] = useStateApp(initialCousin);
  // {slug: replies since this user last had the chat on screen}, from
  // GET /api/chat/unread: null until the first answer.
  const [unread, setUnread] = useStateApp(null);

  // The view and the cousin live in the address, replaced in place (no
  // history entries), so a reload, or a phone app restoring its WebView,
  // comes back where you were. ?user= and ?embed= stay as given;
  // ?meeting= only means something on the meetings view.
  useEffectApp(() => {
    const p = new URLSearchParams(window.location.search);
    p.set("view", view);
    if (activeCousin) p.set("cousin", activeCousin); else p.delete("cousin");
    if (view !== "meetings") p.delete("meeting");
    if (view !== "system") p.delete("tab");
    const next = "?" + p.toString();
    if (next !== window.location.search) {
      window.history.replaceState(window.history.state, "",
        window.location.pathname + next + window.location.hash);
    }
  }, [view, activeCousin]);
  const [clock, setClock] = useStateApp(() => new Date());
  // Reveal cousins/loops marked hidden=true in cousin.toml. Drives sidebar
  // and CousinsView filters; mirrors the Settings visibility toggle.
  const showHidden = (window.useSetting && window.useSetting("showHidden")) || false;
  // On mobile, sidebar starts collapsed. Desktop remembers last state.
  const [sidebarCollapsed, setSidebarCollapsed] = useStateApp(() => {
    if (typeof window !== "undefined" && window.innerWidth <= 820) return true;
    try { return localStorage.getItem("console_sidebar_collapsed") === "1"; }
    catch (e) { return false; }
  });

  // The default active cousin is the first one in the fleet, else none.
  useEffectApp(() => {
    if (activeCousin || !cousins.length) return;
    const first = cousins.find(c => c.type !== "worker" && (showHidden || !c.hidden)) || cousins[0];
    if (first) setActiveCousin(first.slug);
  }, [cousins, activeCousin, showHidden]);

  // The chat user for a cousin: ?user=, else the cousin's operator, else
  // the session user. Null when none of the three exists (the chat view
  // then disables its composer and says why).
  const chatUserFor = (c) => embedUser || (c && c.operator) || sessionUser || "";

  // Narrow-screen detection drives auto-close behaviour on nav selection.
  const [isNarrow, setIsNarrow] = useStateApp(() =>
    typeof window !== "undefined" ? window.innerWidth <= 820 : false);
  useEffectApp(() => {
    const onResize = () => setIsNarrow(window.innerWidth <= 820);
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);

  // Picking a view on mobile should auto-close the sidebar overlay.
  const pickView = (v) => {
    setView(v);
    if (isNarrow) setSidebarCollapsed(true);
  };

  useEffectApp(() => {
    try { localStorage.setItem("console_sidebar_collapsed", sidebarCollapsed ? "1" : "0"); }
    catch (e) { /* private mode / quota / disabled - ignore */ }
  }, [sidebarCollapsed]);

  // The clock is pure client-side; live data arrives over SSE below.
  useEffectApp(() => {
    const id = setInterval(() => setClock(new Date()), 3000);
    return () => clearInterval(id);
  }, []);

  // The unread counts: asked again on every snapshot, fleet refresh and
  // chat-read event; the chat pane hands over the counts its own read
  // mark answered with (fw-chat-unread), so this tab never waits for them.
  const refreshUnread = () => {
    apiGet("/api/chat/unread").then(d => { if (d && d.unread) setUnread(d.unread); });
  };
  useEffectApp(() => {
    const onCounts = (e) => { if (e.detail) setUnread(e.detail); };
    window.addEventListener("fw-chat-unread", onCounts);
    return () => window.removeEventListener("fw-chat-unread", onCounts);
  }, []);
  // Once per browser: an older console kept the read mark here, as the
  // time this browser last had each chat open. Where that time says it
  // saw the cousin's newest reply, that reply's id goes to the server,
  // so a dot this browser had cleared does not come back as a count;
  // then the old marks go.
  useEffectApp(() => {
    if (!unread || !cousins.length || embedMode) return;
    let moved = false;
    try { moved = localStorage.getItem(READ_MOVED_KEY) === "1"; } catch (_e) { return; }
    if (moved) return;
    for (const c of cousins) {
      if (!unread[c.slug] || !c.lastMsgId) continue;
      const user = chatUserFor(c);
      let seen = 0;
      try { seen = parseInt(localStorage.getItem(chatSeenKey(c.slug, user)) || "0", 10); } catch (_e) {}
      if (seen && seen >= (c.lastMsgTs || 0)) {
        apiSend("POST", "/api/chat/read", { cousin: c.slug, user, id: c.lastMsgId })
          .then(({ r, d }) => { if (r.ok && d && d.unread) setUnread(d.unread); })
          .catch(() => {});
      }
    }
    try {
      Object.keys(localStorage).filter(k => k.startsWith("console_chat_seen_"))
        .forEach(k => localStorage.removeItem(k));
      localStorage.setItem(READ_MOVED_KEY, "1");
    } catch (_e) {}
  }, [unread, cousins]);

  // SSE event stream: the server sends a full snapshot on connect, then
  // deltas (docs/reference/console-api.md, "/api/events"). Reconnect backs off from
  // 1 s to 15 s; a reconnect costs a fresh snapshot, never data.
  useEffectApp(() => {
    if (needLogin) return;
    let es = null;
    let cancelled = false;
    let backoffMs = 1000;
    function applyEvent(payload) {
      if (!payload || cancelled) return;
      const { kind, data } = payload;
      if (kind === "snapshot") {
        if (data.cousins) setCousins(data.cousins);
        if (data.loops) setLoops(data.loops);
        refreshUnread();
      } else if (kind === "cousins-refresh") {
        // Periodic full refresh: the rows, and with them the unread
        // counts a new reply has moved.
        if (Array.isArray(data)) setCousins(data);
        refreshUnread();
      } else if (kind === "chat-read") {
        // Some page moved a read mark: ask for this user's counts again
        // (the event names no user and no cousin).
        refreshUnread();
      } else if (kind === "loops-refresh") {
        if (Array.isArray(data)) setLoops(data);
      } else if (kind === "cousin-status") {
        // Optimistic patch; the next refresh confirms.
        setCousins(cs => cs.map(c => c.slug === data.slug ? { ...c, status: data.status } : c));
      } else if (kind === "job-add" || kind === "job-update" || kind === "job-delete") {
        // The jobs view polls its own route; nothing to do at the top level.
      } else if (kind === "cousin-flip") {
        // Re-dispatch as a DOM CustomEvent so FlipModal in cousins.jsx
        // can subscribe without taking a SSE handle of its own.
        window.dispatchEvent(new CustomEvent("fw-cousin-flip", { detail: data }));
      } else if (kind === "cousin-op") {
        // A long operation's step (console/longop.py): ui.jsx useLongOp
        // listens for the re-dispatched window event.
        window.dispatchEvent(new CustomEvent("fw-cousin-op", { detail: data }));
      } else if (kind === "accounts-change") {
        // Re-dispatched like cousin-op: the Accounts view (accounts.jsx)
        // reloads when another session changed an entry or a key.
        window.dispatchEvent(new CustomEvent("fw-accounts-change", { detail: data }));
      } else if (kind === "meeting-change") {
        // Re-dispatched like cousin-flip: the Meetings view refetches
        // its list and the open thread without a SSE handle of its own.
        window.dispatchEvent(new CustomEvent("fw-meeting-change", { detail: data }));
      } else if (kind === "decisions-refresh") {
        // Re-dispatched like meeting-change: the open chat's pinned decisions
        // and the decisions tab refetch (decisions.jsx).
        window.dispatchEvent(new CustomEvent("fw-decisions-refresh", { detail: data }));
      } else if (kind === "staff-change") {
        // Re-dispatched: staff.jsx reads the register again.
        window.dispatchEvent(new CustomEvent("fw-staff-change", { detail: data }));
      } else if (kind === "tracker-change" || kind === "loop-fire") {
        // Views that care poll their own routes.
      }
    }
    function open() {
      if (cancelled) return;
      try {
        es = new EventSource("/api/events");
        es.onmessage = (ev) => {
          try {
            applyEvent(JSON.parse(ev.data));
            backoffMs = 1000;
          } catch (_) { /* ignore parse errors */ }
        };
        es.onerror = () => {
          try { es.close(); } catch (_) {}
          if (!cancelled) {
            setTimeout(open, Math.min(backoffMs, 15000));
            backoffMs = Math.min(backoffMs * 2, 15000);
          }
        };
      } catch (e) {
        console.error("EventSource failed, no live updates:", e);
      }
    }
    open();
    return () => {
      cancelled = true;
      try { if (es) es.close(); } catch (_) {}
    };
  }, [needLogin]);

  // Keyboard nav: Ctrl/Cmd + the digit on each NAV entry, and 5 and 0 for
  // the System tabs that were Loops and Settings.
  useEffectApp(() => {
    const onKey = (e) => {
      if (e.target.tagName === "INPUT" || e.target.tagName === "TEXTAREA") return;
      if (e.metaKey || e.ctrlKey) {
        const tab = SYSTEM_TAB_KEYS[e.key];
        if (tab) { e.preventDefault(); openSystemTab(tab, setView); return; }
        const hit = navEntries().find(n => n.kbd && n.kbd === e.key);
        if (hit) { e.preventDefault(); setView(hit.id); }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  // Restart-in-flight banner: fires when the Settings process-control
  // panel dispatches a 'fw-restart' CustomEvent. We poll /api/cousins every
  // 800ms until the console is up, then hide.
  const [restartState, setRestartState] = useStateApp(null);
  useEffectApp(() => {
    const onRestart = (ev) => {
      const d = ev.detail || {};
      setRestartState({ target: d.target || "console", startedAt: Date.now(), ready: false });
      let tries = 0;
      // Bumps an internal counter every second so the banner's "Ns" elapsed
      // display actually updates during the poll.
      const tickId = setInterval(() => setRestartState(s => s && !s.ready && { ...s, _t: Date.now() }), 1000);
      const id = setInterval(async () => {
        tries += 1;
        try {
          const r = await fetch("/api/cousins", { cache: "no-store" });
          if (r.ok) {
            clearInterval(id); clearInterval(tickId);
            setRestartState(s => s && { ...s, ready: true });
            setTimeout(() => setRestartState(null), 2500);
            return;
          }
        } catch (_e) { /* ignore */ }
        if (tries > 60) { clearInterval(id); clearInterval(tickId); setRestartState(null); }
      }, 800);
    };
    window.addEventListener("fw-restart", onRestart);
    return () => window.removeEventListener("fw-restart", onRestart);
  }, []);

  // One reading of the fleet for the sidebar: how many cousins wait on a
  // person (the Overview entry's count), from the rows the SSE keeps.
  const health = window.fleetHealth
    ? fleetHealth(cousins.filter(c => showHidden || !c.hidden), clock.getTime()) : null;

  if (auth === null) {
    return <div style={{ padding: 20, fontFamily: "var(--mono)", color: "var(--fg-3)" }}>connecting...</div>;
  }
  if (needLogin) {
    return <LoginScreen onLogin={(user) => setAuth(a => ({ ...(a || {}), user, configured: true }))} />;
  }

  return (
    <div className={`shell ${sidebarCollapsed ? "sidebar-collapsed" : ""}`}>
      <header className="topbar">
        <button
          className="btn ghost"
          onClick={() => setSidebarCollapsed(v => !v)}
          title={sidebarCollapsed ? "expand sidebar" : "collapse sidebar"}
          style={{ minHeight: 24, padding: "0 6px", fontSize: 12, marginRight: 4 }}
        >{sidebarCollapsed ? "›" : "‹"}</button>
        <img className="brand-icon" src="favicon.svg" alt="" aria-hidden="true" />
        <span className="brand">cousins<span className="dim">//</span>console</span>
        {build && <span className="build">{build.repo_url ? <a href={build.repo_url} title={build.repo_url} target="_blank" rel="noopener noreferrer">v{build.version}</a> : `v${build.version}`}{build.commit ? " " : ""}{build.commit ? (build.commit_url ? <a href={build.commit_url} title={build.commit_url} target="_blank" rel="noopener noreferrer">{build.commit}</a> : build.commit) : ""}</span>}
        <span className="spacer" />
        <HealthBadge />
        <button
          className="btn ghost"
          onClick={() => {
            const cur = (window.__fwSettings || {});
            const next = { ...cur, showHidden: !cur.showHidden };
            try { localStorage.setItem(SETTINGS_KEY, JSON.stringify(next)); } catch (_e) {}
            if (typeof window.applySettings === "function") window.applySettings(next);
          }}
          title={showHidden ? "showing hidden cousins + loops (click to hide)" : "show hidden cousins + loops"}
          style={{ minHeight: 24, padding: "0 8px", marginRight: 8, color: showHidden ? "var(--accent)" : "var(--fg-3)" }}
        >{showHidden ? I.eye : I.eyeOff}</button>
        {sessionUser && <span className="stat" title="session user">{sessionUser}</span>}
        <span className="stat">{clock.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}</span>
      </header>

      <nav className="sidebar">
        <div className="section-label">framework</div>
        {navEntries().map(n => (
          <div key={n.id} className={`navitem ${view === n.id ? "active" : ""}`} onClick={() => pickView(n.id)}
               title={n.kbd ? `ctrl/cmd + ${n.kbd}` : n.label}>
            <span className="icon">{n.icon}</span>
            <span>{n.label}</span>
            {n.id === "overview" && health && health.needs > 0 && (
              <span className="nav-count" title={`${health.needs} cousin${health.needs === 1 ? "" : "s"} waiting on a person`}>{health.needs}</span>
            )}
          </div>
        ))}
        <SidebarGroups
          cousins={cousins}
          activeCousin={activeCousin}
          view={view}
          showHidden={showHidden}
          unread={unread}
          onPick={(slug) => { setActiveCousin(slug); pickView("chat"); }}
        />

        <div style={{ flex: 1 }} />
      </nav>

      <main className="main">
        <MainHeader view={view} cousins={cousins} activeCousin={activeCousin} />
        <div className="main-body">
          {view === "chat"     && window.ChatView && <ChatView activeCousin={activeCousin} cousins={cousins} embedUser={embedUser} sessionUser={sessionUser} embed={embedMode} />}
          {view === "cousins"  && <CousinsView cousins={cousins} setCousins={setCousins} setActiveCousin={(s) => { setActiveCousin(s); pickView("chat"); }} />}
          {view === "jobs"     && <JobsView />}
          {view === "memory"   && <MemoryView />}
          {view === "tokens"   && <TokensView cousins={cousins} />}
          {view === "tracker"  && <TrackerView cousins={cousins} />}
          {view === "meetings" && window.MeetingsView && <MeetingsView cousins={cousins} sessionUser={sessionUser} initialMeeting={initialMeeting} />}
          {view === "overview" && <HostView onOpen={(slug) => { setActiveCousin(slug); pickView("chat"); }} />}
          {registeredView(view) && (
            <SlotBoundary label={"view/" + view}>
              <SlotEntry entry={registeredView(view)}
                         props={{ cousins, sessionUser, loops, auth, setAuth,
                                  onOpen: (slug) => { setActiveCousin(slug); pickView("chat"); } }} />
            </SlotBoundary>
          )}
        </div>
      </main>

      {restartState && (
        <div style={{
          position: "fixed", left: 16, right: 16, bottom: 40, zIndex: 50,
          background: restartState.ready
            ? "oklch(from var(--green) l c h / 0.16)"
            : "oklch(from var(--amber) l c h / 0.16)",
          border: `1px solid ${restartState.ready ? "var(--green)" : "var(--amber)"}`,
          borderRadius: 4, padding: "10px 14px",
          fontFamily: "var(--mono)", fontSize: 12,
          color: restartState.ready ? "var(--green)" : "var(--amber)",
          display: "flex", gap: 10, alignItems: "center",
        }}>
          <span>{restartState.ready ? "✓" : "⟳"}</span>
          <span>
            {restartState.ready
              ? `${restartState.target} back up`
              : `restarting ${restartState.target}... ${Math.round((Date.now() - restartState.startedAt) / 1000)}s`}
          </span>
        </div>
      )}

    </div>
  );
}

// The grade beside the name in the chat's header.
function ChatGrade({ slug }) {
  const staff = useStaff();
  const grade = staffEntry(staff, "grades", staffPerson(staff, slug).grade);
  return grade ? <> <GradeSign grade={grade} size={16} /></> : null;
}

function MainHeader({ view, cousins, activeCousin }) {
  const c = cousins.find(x => x.slug === activeCousin);
  // The cousin's state in words beside its dot (views.jsx fleetState).
  const st = c && window.fleetState ? fleetState(c) : null;
  const titles = {
    chat: c ? (c.name || c.slug) : "Chat",
    cousins: "Staff",
    jobs: "Jobs",
    memory: "Memory",
    tokens: "Tokens",
    tracker: "Tracker",
    meetings: "Meetings",
    overview: "Overview",
  };
  const paths = {
    chat: "/console/chat/@" + (activeCousin || "-"),
    cousins: "/console/staff",
    jobs: "/console/jobs",
    memory: "/console/memory",
    tokens: "/console/tokens",
    tracker: "/console/tracker",
    meetings: "/console/meetings",
    overview: "/console/host",
  };
  const extra = window.registeredView ? registeredView(view) : null;
  // On a phone the chat's status is one line: dot, state, model (cut with
  // an ellipsis). The slug is the title above it; the heartbeat is in the
  // inspector.
  const mobile = window.useMobileLayout ? useMobileLayout() : false;
  return (
    <div className="main-header">
      <h1>{titles[view] || (extra && extra.label) || view}{view === "chat" && c && <ChatGrade slug={c.slug} />}</h1>
      <span className="path">{paths[view] || (extra ? "/console/" + view : "")}</span>
      <span className="spacer" />
      {view === "chat" && c && mobile && (
        <span className="hdr-meta hdr-meta-m">
          <span className={"led " + (st ? st.tone : "gray") + (st && st.pulse ? " pulse" : "")} />
          <span className={"fleet-state tone-" + (st ? st.tone : "gray")}>{st ? st.word : c.status}</span>
          {c.model && <span className="hdr-model">&middot; {c.model}</span>}
          {c.chat === "down" && <span className="hdr-down">&middot; chat server down</span>}
        </span>
      )}
      {view === "chat" && c && !mobile && (
        <span className="hdr-meta">
          <span className={"led " + (st ? st.tone : "gray") + (st && st.pulse ? " pulse" : "")} />
          <span className={"fleet-state tone-" + (st ? st.tone : "gray")}>{st ? st.word : c.status}</span> · {c.slug}{c.model ? ` · ${c.model}` : ""} · heartbeat {c.heartbeat}s{c.chat === "down" ? " · chat server down" : ""}
        </span>
      )}
    </div>
  );
}

ReactDOM.createRoot(document.getElementById("root")).render(<App />);
