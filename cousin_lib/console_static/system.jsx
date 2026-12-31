// System and install config: this package's own file (index.html's package block).
// Its routes are cousin_lib/console/routes_system.py.
//
// The System view (registerView "system"): the supervisor's children,
// every cousin's one-shot schedules, console users, back up now, the
// install-wide agent defaults and the install config editors. A cousin's
// own schedules also sit in its inspector (slot inspector.panels).
//
// Secrets are write-only (SecretField, cleared before it posts); a
// destructive action asks twice (SysConfirmButton) or for a typed name; a
// change that needs a restart says which service and offers the console's
// existing restart route, nothing more.

// ---- small pieces ----------------------------------------------------------

function SysNote({ msg }) {
  if (!msg) return null;
  return <div style={{ margin: "6px 0" }}>
    <span className={`pill ${msg.ok ? "green" : "red"}`}>{msg.ok ? "ok" : "refused"}</span>
    <span className="mono" style={{ marginLeft: 8, fontSize: 11, color: "var(--fg-2)" }}>{msg.text}</span>
  </div>;
}

// A button that asks once more: the first click arms it for four seconds.
function SysConfirmButton({ label, confirmLabel = "click again to confirm", onConfirm, tone = "danger",
                         disabled = false, small = true }) {
  const [armed, setArmed] = React.useState(false);
  React.useEffect(() => {
    if (!armed) return;
    const t = setTimeout(() => setArmed(false), 4000);
    return () => clearTimeout(t);
  }, [armed]);
  const style = small ? { fontSize: 10, padding: "2px 8px", minHeight: 18 } : undefined;
  return <button className={`btn ${tone}`} style={style} disabled={disabled}
                 onClick={() => { if (!armed) { setArmed(true); return; } setArmed(false); onConfirm(); }}>
    {armed ? confirmLabel : label}
  </button>;
}

async function sysSend(method, path, body) {
  try {
    const { r, d } = await apiSend(method, path, body);
    return { ok: r.ok && d && d.ok !== false, d: d || {}, status: r.status };
  } catch (e) {
    return { ok: false, d: { error: String(e.message || e) }, status: 0 };
  }
}

// What a saved change needs before it takes effect. The console's own
// restart is the one service control offered here (its existing route);
// a cousin restarts from its inspector.
function SysRestartOffer({ restart, applies }) {
  const [msg, setMsg] = React.useState(null);
  if (!restart) {
    return applies ? <div className="field"><span className="hint">{applies}</span></div> : null;
  }
  const go = async () => {
    const res = await sysSend("POST", restart.route || "/api/admin/restart/framework");
    if (!res.ok) { setMsg({ ok: false, text: res.d.error || `HTTP ${res.status}` }); return; }
    setMsg({ ok: true, text: res.d.supervised === false
      ? "the console is not supervised: this restart is a stop; start it again by hand"
      : "console restart kicked off" });
    window.dispatchEvent(new CustomEvent("fw-restart", { detail: { target: "console", etaSeconds: res.d.eta_seconds || 4 } }));
  };
  return <div className="field">
    <span className="hint">{applies}. Needs a restart of: {(restart.services || []).join(", ")}.
      {restart.note ? " " + restart.note + "." : ""}</span>
    {(restart.services || []).includes("console") &&
      <div><SysConfirmButton label="restart console" onConfirm={go} /></div>}
    <SysNote msg={msg} />
  </div>;
}

function SysPanel({ title, sub, right, children }) {
  return <div className="panel" style={{ marginTop: 14 }}>
    <div className="panel-hdr">
      <span className="title">{title}</span>
      {sub && <span className="mono" style={{ color: "var(--fg-3)", fontSize: 11, marginLeft: 8 }}>{sub}</span>}
      <span style={{ flex: 1 }} />
      {right}
    </div>
    <div className="panel-body" style={{ padding: 14, display: "flex", flexDirection: "column", gap: 10 }}>
      {children}
    </div>
  </div>;
}

// ---- the supervisor ----------------------------------------------------------

function SysSupervisorPanel() {
  const [st, setSt] = React.useState(null);
  const [failed, setFailed] = React.useState(false);
  const [msg, setMsg] = React.useState(null);
  const [busy, setBusy] = React.useState(null);
  const load = React.useCallback(async () => {
    const d = await apiGet("/api/system/supervisor");
    if (d) { setSt(d); setFailed(false); } else setFailed(true);
  }, []);
  React.useEffect(() => {
    load();
    const id = setInterval(load, 5000);
    return () => clearInterval(id);
  }, [load]);
  const act = async (op, child, extra) => {
    setBusy(child + op);
    const path = op === "start" ? "/api/system/supervisor/start" : "/api/system/supervisor/stop";
    const res = await sysSend("POST", path, { child, ...(extra || {}) });
    setBusy(null);
    setMsg(res.ok ? { ok: true, text: `${child}: ${res.d.state || op}` }
                  : { ok: false, text: res.d.error || `HTTP ${res.status}` });
    load();
  };
  const reload = async () => {
    const res = await sysSend("POST", "/api/system/supervisor/reload");
    setMsg(res.ok ? { ok: true, text: `rescanned: added ${(res.d.added || []).join(", ") || "-"}; removed ${(res.d.removed || []).join(", ") || "-"}` }
                  : { ok: false, text: res.d.error || `HTTP ${res.status}` });
    load();
  };
  const restartConsole = async () => {
    const res = await sysSend("POST", "/api/admin/restart/framework");
    setMsg(res.ok ? { ok: true, text: "console restart kicked off" } : { ok: false, text: res.d.error || "refused" });
    if (res.ok) window.dispatchEvent(new CustomEvent("fw-restart", { detail: { target: "console", etaSeconds: res.d.eta_seconds || 4 } }));
  };
  const small = { fontSize: 10, padding: "2px 8px", minHeight: 18 };
  return <SysPanel title="supervisor" sub={st && st.running ? `pid ${st.pid} · up since ${st.started || "-"}` : ""}
                right={st && st.running && <button className="btn" style={small} onClick={reload}>reload</button>}>
    <SysNote msg={msg} />
    {failed && <SysNote msg={{ ok: false, text: "the console did not answer /api/system/supervisor" + (st ? "; showing the last answer" : "") }} />}
    {!st ? (!failed && <span className="muted">loading...</span>) : !st.running ? (
      <div className="field"><span className="hint">{st.running === false ? "no cousin-supervisor runs for this install" : "the supervisor did not answer"}: {st.reason}</span></div>
    ) : (
      <div className="table-scroll">
        <table className="data sys-children">
          <thead><tr><th>child</th><th>state</th><th className="num">pid</th><th className="num">restarts</th><th>since</th><th>reason</th><th></th></tr></thead>
          <tbody>
            {st.children.map(row => {
              const a = row.actions || {};
              return <tr key={row.name}>
                <td className="mono">{row.name}</td>
                <td><StatePill state={row.state === "failing" ? "failed" : row.state === "backoff" ? "degraded" : row.state} /></td>
                <td className="num">{row.pid || "-"}</td>
                <td className="num">{row.restarts}</td>
                <td className="muted mono">{row.since || "-"}</td>
                <td className="muted">{row.reason || (row.last_exit != null ? `last exit ${row.last_exit}` : "")}</td>
                <td style={{ whiteSpace: "nowrap" }}>
                  {a.start && row.state !== "running" &&
                    <button className="btn" style={small} disabled={busy === row.name + "start"} onClick={() => act("start", row.name)}>start</button>}
                  {a.stop && row.state !== "stopped" &&
                    <SysConfirmButton label="stop" confirmLabel={a.confirm === "loops" ? "stops every loop: confirm" : "click again to stop"}
                                   disabled={busy === row.name + "stop"}
                                   onConfirm={() => act("stop", row.name, a.confirm ? { confirm: a.confirm } : null)} />}
                  {a.restart && <SysConfirmButton label="restart" onConfirm={restartConsole} />}
                  {!a.start && !a.stop && !a.restart && <span className="muted" title={a.why}>follows its runner</span>}
                </td>
              </tr>;
            })}
          </tbody>
        </table>
      </div>
    )}
    <span className="hint mono" style={{ fontSize: 11, color: "var(--fg-3)" }}>
      the console restarts through its own route and is never stopped from here; a bridge follows its runner cousin
    </span>
  </SysPanel>;
}

// ---- schedules -----------------------------------------------------------------

function SchedulesPanel({ slug, cousins }) {
  const fixed = !!slug;
  const [rows, setRows] = React.useState([]);
  const [history, setHistory] = React.useState(false);
  const [target, setTarget] = React.useState(slug || "");
  const [when, setWhen] = React.useState("in 30m");
  const [prompt, setPrompt] = React.useState("");
  const [msg, setMsg] = React.useState(null);
  const local = (cousins || []).filter(c => !c.remote && c.type !== "remote");
  const load = React.useCallback(async () => {
    const base = fixed ? `/api/cousins/${slug}/schedules` : "/api/system/schedules";
    const d = await apiGet(history ? base + "?all=1" : base);
    if (d) setRows(d.schedules || []);
  }, [slug, fixed, history]);
  React.useEffect(() => { load(); }, [load]);
  React.useEffect(() => { if (!target && local.length) setTarget(local[0].slug); }, [local.length]);
  const add = async () => {
    const res = await sysSend("POST", `/api/cousins/${target}/schedules`, { when, prompt });
    if (res.ok) { setPrompt(""); setMsg({ ok: true, text: `#${res.d.schedule.id} for ${target} at ${res.d.schedule.when}` }); }
    else setMsg({ ok: false, text: res.d.error || `HTTP ${res.status}` });
    load();
  };
  const cancel = async (row) => {
    const res = await sysSend("POST", `/api/cousins/${row.cousin}/schedules/${row.id}/cancel`);
    setMsg(res.ok ? { ok: true, text: `#${row.id} cancelled` } : { ok: false, text: res.d.error || "refused" });
    load();
  };
  const small = { fontSize: 10, padding: "2px 8px", minHeight: 18 };
  return <SysPanel title="schedules" sub="one-shot prompts (cousin-schedule)"
                right={<label className="mono" style={{ fontSize: 11 }}>
                  <input type="checkbox" checked={history} onChange={e => setHistory(e.target.checked)} /> history</label>}>
    <SysNote msg={msg} />
    {rows.length === 0 ? <span className="muted" style={{ fontSize: 12 }}>nothing {history ? "scheduled" : "pending"}</span> : (
      <div className="table-scroll">
        <table className="data sys-schedules">
          <thead><tr><th className="num">#</th>{!fixed && <th>cousin</th>}<th>when</th><th>status</th><th>prompt</th><th></th></tr></thead>
          <tbody>{rows.map(row => <tr key={row.id}>
            <td className="num">{row.id}</td>
            {!fixed && <td className="mono">{row.cousin}</td>}
            <td className="mono">{row.when}</td>
            <td><Pill tone={row.status === "pending" ? "amber" : row.status === "fired" ? "green" : "gray"}>{row.status}</Pill></td>
            <td style={{ whiteSpace: "pre-wrap", wordBreak: "break-word" }}>{row.prompt}</td>
            <td>{row.status === "pending" && <SysConfirmButton label="cancel" onConfirm={() => cancel(row)} />}</td>
          </tr>)}</tbody>
        </table>
      </div>
    )}
    <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "flex-end" }}>
      {!fixed && <select className="sel-inline" value={target} onChange={e => setTarget(e.target.value)}>
        {local.map(c => <option key={c.slug} value={c.slug}>{c.slug}</option>)}
      </select>}
      <input className="txt" style={{ width: 170 }} value={when} onChange={e => setWhen(e.target.value)}
             placeholder="in 30m / tomorrow 06:30 / 2026-10-01T09:00" />
      <textarea className="txt" style={{ flex: "1 1 240px", minHeight: 40 }} value={prompt}
                onChange={e => setPrompt(e.target.value)} placeholder="the prompt the cousin receives, marked as scheduled" />
      <button className="btn primary" style={small} disabled={!target || !prompt.trim() || !when.trim()} onClick={add}>schedule</button>
    </div>
  </SysPanel>;
}

// ---- outbox ---------------------------------------------------------------------

function SysOutboxPanel() {
  const [rows, setRows] = React.useState(null);
  const load = React.useCallback(async () => {
    const d = await apiGet("/api/system/outbox");
    setRows(d ? d.rows || [] : []);
  }, []);
  React.useEffect(() => { load(); const id = setInterval(load, 15000); return () => clearInterval(id); }, [load]);
  const tone = { pending: "amber", delivered: "green", gave_up: "red" };
  return <SysPanel title="outbox" sub="messages to external peers sent again under the same id until they land (up to 14 min)">
    {rows === null ? <span className="muted">loading...</span> : rows.length === 0
      ? <span className="muted" style={{ fontSize: 12 }}>nothing kept: every message to an external peer was confirmed on its first try</span>
      : <div className="table-scroll">
          <table className="data">
            <thead><tr><th>msg_id</th><th>from</th><th>to</th><th>state</th><th className="num">tries</th><th>last error</th><th>message</th></tr></thead>
            <tbody>{rows.map(r => <tr key={r.id}>
              <td className="mono" title={r.msg_id}>{r.msg_id.slice(0, 8)}</td>
              <td className="mono">{r.sender}</td>
              <td className="mono">{r.dest}</td>
              <td><Pill tone={tone[r.state] || "gray"}>{r.state.replace("_", " ")}</Pill></td>
              <td className="num">{r.attempts}</td>
              <td style={{ wordBreak: "break-word" }}>{r.last_error || ""}</td>
              <td style={{ whiteSpace: "pre-wrap", wordBreak: "break-word" }}>{r.message.length > 160 ? r.message.slice(0, 157) + "..." : r.message}</td>
            </tr>)}</tbody>
          </table>
        </div>}
  </SysPanel>;
}

// ---- console users --------------------------------------------------------------

function SysUsersPanel() {
  const [st, setSt] = React.useState(null);
  const [name, setName] = React.useState("");
  const [pw, setPw] = React.useState("");
  const [pw2, setPw2] = React.useState("");
  const [msg, setMsg] = React.useState(null);
  const [resetFor, setResetFor] = React.useState(null);
  const [removeFor, setRemoveFor] = React.useState(null);
  const [typed, setTyped] = React.useState("");
  const load = React.useCallback(async () => setSt(await apiGet("/api/system/users")), []);
  React.useEffect(() => { load(); }, [load]);
  const add = async () => {
    if (pw !== pw2) { setMsg({ ok: false, text: "the passwords differ" }); return; }
    const body = { name, password: pw };
    setPw(""); setPw2("");
    const res = await sysSend("POST", "/api/system/users", body);
    if (res.ok) {
      setName("");
      setMsg({ ok: true, text: res.d.logged_in ? `${res.d.user} added; this browser is now logged in as ${res.d.user}` : `${res.d.user} added` });
    } else setMsg({ ok: false, text: res.d.error || `HTTP ${res.status}` });
    load();
  };
  const reset = async (user, value) => {
    const res = await sysSend("POST", `/api/system/users/${encodeURIComponent(user)}/password`, { password: value });
    setMsg(res.ok ? { ok: true, text: `password reset for ${user}; their sessions end` } : { ok: false, text: res.d.error || "refused" });
    setResetFor(null);
  };
  const remove = async (user) => {
    const res = await sysSend("POST", `/api/system/users/${encodeURIComponent(user)}/remove`, { confirm: typed });
    setMsg(res.ok ? { ok: true, text: `${user} removed` } : { ok: false, text: res.d.error || "refused" });
    setRemoveFor(null); setTyped("");
    load();
  };
  const small = { fontSize: 10, padding: "2px 8px", minHeight: 18 };
  const users = (st && st.users) || [];
  return <SysPanel title="console users" sub={st && !st.configured ? "auth not configured: the network guard is the only boundary" : "passwords are write-only"}>
    <SysNote msg={msg} />
    {users.length > 0 && <table className="data sys-users">
      <thead><tr><th>user</th><th></th></tr></thead>
      <tbody>{users.map(u => <tr key={u}>
        <td className="mono">{u}{st.me === u && <span className="muted"> (you)</span>}</td>
        <td style={{ display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center" }}>
          {st.me !== u && resetFor !== u && <button className="btn" style={small} onClick={() => setResetFor(u)}>reset password</button>}
          {resetFor === u && <SysPasswordReset user={u} onCancel={() => setResetFor(null)}
                                               onSubmit={v => reset(u, v)} />}
          {st.me !== u && users.length > 1 && removeFor !== u &&
            <button className="btn danger" style={small} onClick={() => { setRemoveFor(u); setTyped(""); }}>remove</button>}
          {removeFor === u && <>
            <input className="txt" style={{ width: 150 }} value={typed} onChange={e => setTyped(e.target.value)}
                   placeholder={`type ${u} to confirm`} autoComplete="off" />
            <button className="btn danger" style={small} disabled={typed !== u} onClick={() => remove(u)}>remove {u}</button>
            <button className="btn" style={small} onClick={() => setRemoveFor(null)}>cancel</button>
          </>}
          {st.me === u && <span className="muted" style={{ fontSize: 11 }}>change your own password in Settings</span>}
        </td>
      </tr>)}</tbody>
    </table>}
    <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
      <input className="txt" style={{ width: 150 }} value={name} onChange={e => setName(e.target.value)} placeholder="new user" autoComplete="off" />
      <input className="txt" style={{ width: 170 }} type="password" value={pw} onChange={e => setPw(e.target.value)} placeholder="password (8+)" autoComplete="new-password" />
      <input className="txt" style={{ width: 170 }} type="password" value={pw2} onChange={e => setPw2(e.target.value)} placeholder="again" autoComplete="new-password" />
      <button className="btn primary" style={small} disabled={!name || !pw || !pw2} onClick={add}>add user</button>
    </div>
    {st && !st.configured && <span className="hint" style={{ fontSize: 11, color: "var(--fg-3)" }}>
      the first user closes the console to everyone without a session; this browser is logged in as that user.</span>}
  </SysPanel>;
}

// A new password for another user: typed twice, sent exactly as typed
// (spaces are part of a password), both boxes cleared before it goes out.
function SysPasswordReset({ user, onSubmit, onCancel }) {
  const [pw, setPw] = React.useState("");
  const [pw2, setPw2] = React.useState("");
  const [err, setErr] = React.useState(null);
  const small = { fontSize: 10, padding: "2px 8px", minHeight: 18 };
  const send = () => {
    if (!pw || !pw2) return;
    if (pw !== pw2) { setErr("the passwords differ"); return; }
    const value = pw;
    setPw(""); setPw2(""); setErr(null);
    onSubmit(value);
  };
  return <span style={{ display: "inline-flex", gap: 6, flexWrap: "wrap", alignItems: "center" }}>
    <input className="txt" style={{ width: 160 }} type="password" value={pw} autoFocus autoComplete="new-password"
           placeholder={`new password for ${user} (8+)`} onChange={e => setPw(e.target.value)} />
    <input className="txt" style={{ width: 120 }} type="password" value={pw2} autoComplete="new-password"
           placeholder="again" onChange={e => setPw2(e.target.value)}
           onKeyDown={e => { if (e.key === "Enter") send(); }} />
    <button className="btn primary" style={small} disabled={!pw || !pw2} onClick={send}>reset</button>
    <button className="btn" style={small} onClick={() => { setPw(""); setPw2(""); onCancel(); }}>cancel</button>
    {err && <span className="pill red">{err}</span>}
  </span>;
}

// ---- backup ------------------------------------------------------------------------

const SYS_BACKUP_KEY = "console_system_backup_dest";

function SysBackupPanel({ cousins }) {
  const local = (cousins || []).filter(c => !c.remote && c.type !== "remote").map(c => c.slug).sort();
  const [dest, setDest] = React.useState(() => { try { return localStorage.getItem(SYS_BACKUP_KEY) || ""; } catch (_e) { return ""; } });
  const [pick, setPick] = React.useState(null);  // null = every cousin
  const [msg, setMsg] = React.useState(null);
  const [started, setStarted] = React.useState([]);
  const chosen = pick || local;
  const toggle = (slug) => {
    const cur = new Set(chosen);
    if (cur.has(slug)) cur.delete(slug); else cur.add(slug);
    setPick([...cur].sort());
  };
  const run = async () => {
    try { localStorage.setItem(SYS_BACKUP_KEY, dest); } catch (_e) { /* private window */ }
    const res = await sysSend("POST", "/api/system/backup", { dest, slugs: pick ? chosen : "all" });
    if (!res.ok) { setMsg({ ok: false, text: res.d.error || `HTTP ${res.status}` }); return; }
    const busy = Object.entries(res.d.busy || {});
    setMsg({ ok: true, text: `backing up ${Object.keys(res.d.ops).length} into ${res.d.dest}` + (busy.length ? `; busy: ${busy.map(([s]) => s).join(", ")}` : "") });
    setStarted(Object.keys(res.d.ops));
  };
  const small = { fontSize: 10, padding: "2px 8px", minHeight: 18 };
  return <SysPanel title="backup" sub="cousin-backup: databases, memory and core files">
    <div className="field">
      <label>destination</label>
      <input className="txt" value={dest} onChange={e => setDest(e.target.value)} placeholder="/an/absolute/directory" />
      <span className="hint">absolute, an existing directory the console can write; never inside the install's cousins/, config/ or .secrets/. Each cousin lands in &lt;dest&gt;/&lt;slug&gt;/&lt;date&gt;/.</span>
    </div>
    <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
      {local.map(slug => <label key={slug} className="mono" style={{ fontSize: 11 }}>
        <input type="checkbox" checked={chosen.includes(slug)} onChange={() => toggle(slug)} /> {slug}</label>)}
    </div>
    <div><button className="btn primary" style={small} disabled={!dest.trim() || !chosen.length} onClick={run}>back up now</button></div>
    <SysNote msg={msg} />
    {started.map(slug => <div key={slug}><span className="mono" style={{ fontSize: 11 }}>{slug}</span>
      <LongOpStatus slug={slug} kind="backup" /></div>)}
  </SysPanel>;
}

// ---- standby: a cousin's copy on another machine, and the mirrors kept here --------------

function SysStandbyPanel({ cousins }) {
  const local = (cousins || []).filter(c => !c.remote && c.type !== "remote" && c.type !== "worker").map(c => c.slug).sort();
  const [slug, setSlug] = React.useState("");
  const [data, setData] = React.useState(null);
  const [form, setForm] = React.useState({ target: "", every_minutes: 15, secrets: false, best_effort: false });
  const [confirm, setConfirm] = React.useState("");
  const [msg, setMsg] = React.useState(null);
  const [op] = useLongOp(slug);
  const small = { fontSize: 10, padding: "2px 8px", minHeight: 18 };
  const load = React.useCallback(async () => {
    if (!slug) { setData(null); return; }
    const d = await apiGet(`/api/cousins/${slug}/standby`);
    setData(d);
    if (d && d.settings) setForm(d.settings);
  }, [slug]);
  React.useEffect(() => { load(); }, [load, op && op.status]);
  const act = async (path, body) => {
    const res = await sysSend("POST", path, body || {});
    setConfirm("");
    setMsg(res.ok ? (res.d.mirror ? { ok: true, text: `no more syncs; the mirror stays in ${res.d.mirror}` } : null)
      : { ok: false, text: res.d.error || `HTTP ${res.status}` });
    load();
  };
  const on = data && data.settings, last = (data && data.status) || {};
  const busy = op && op.status === "running";

  const [kept, setKept] = React.useState(null);
  const [keptOp, setKeptOp] = React.useState(null);
  const loadKept = React.useCallback(async () => setKept(await apiGet("/api/system/standbys")), []);
  React.useEffect(() => { loadKept(); }, [loadKept]);
  const follow = async (name) => {
    const d = await apiGet(`/api/system/standbys/${name}/op`);
    if (d) setKeptOp({ slug: name, ...d.op });
    if (!d || (d.op && d.op.status === "running")) setTimeout(() => follow(name), 1000);
    else loadKept();
  };
  const promote = async (row, force) => {
    const res = await sysSend("POST", `/api/system/standbys/${row.slug}/promote`, { force });
    if (res.ok) follow(row.slug);
    else setKeptOp({ slug: row.slug, status: "failed", error: res.d.error || `HTTP ${res.status}` });
  };
  return <SysPanel title="standby" sub="cousin-standby: a copy of a cousin on another machine, ready to take over">
    <div className="field">
      <label>cousin</label>
      <select className="sel" aria-label="cousin with a standby" value={slug} onChange={e => { setSlug(e.target.value); setMsg(null); setForm({ target: "", every_minutes: 15, secrets: false, best_effort: false }); }}>
        <option value="">a cousin</option>
        {local.map(s => <option key={s} value={s}>{s}</option>)}
      </select>
    </div>
    {slug && data && <>
      {data.error && <div className="longop-error">{data.error}</div>}
      <div className="field">
        <label>the other machine</label>
        <input className="txt" aria-label="ssh destination" value={form.target} onChange={e => setForm({ ...form, target: e.target.value })} placeholder="user@host" />
        <span className="hint">an ssh destination this machine logs in to without a password; it needs python3 and git</span>
      </div>
      <label style={{ fontSize: 11 }}>every <input className="txt" type="number" min="5" max="10080" aria-label="minutes between syncs" style={{ width: 80 }} value={form.every_minutes}
        onChange={e => setForm({ ...form, every_minutes: Number(e.target.value) })} /> minutes</label>
      <label style={{ fontSize: 11 }}><input type="checkbox" checked={form.secrets} onChange={e => setForm({ ...form, secrets: e.target.checked })} /> keep its secrets there too (not encrypted)</label>
      <label style={{ fontSize: 11 }}><input type="checkbox" checked={form.best_effort} onChange={e => setForm({ ...form, best_effort: e.target.checked })} /> that machine is not always on (no fault until the copy is a week old)</label>
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
        <button className="btn primary" style={small} disabled={busy || !form.target.trim()} onClick={() => act(`/api/cousins/${slug}/standby`, form)}>{on ? "save and sync" : "set up"}</button>
        {op && op.kind === "standby" && op.status === "failed" && (op.error || "").includes("--replace") && <button className="btn" style={small} onClick={() => act(`/api/cousins/${slug}/standby`, { ...form, replace: true })}>{slug} lives here now: set the old mirror aside</button>}
        {on && <button className="btn" style={small} disabled={busy} onClick={() => act(`/api/cousins/${slug}/standby/sync`)}>sync now</button>}
        {on && <button className="btn" style={small} disabled={busy} onClick={() => act(`/api/cousins/${slug}/standby/off`)}>turn off</button>}
      </div>
      {on && last.synced_at && <div data-standby-status="" style={{ fontSize: 12 }}>
        <StatePill state={last.ok ? "done" : "failed"} /> synced {fmtAgo(Date.now() / 1000 - last.synced_at)} to {last.host || last.target}: {last.files} of {last.total_files} files, {(last.bytes / 1e6).toFixed(1)} MB, {last.seconds} s
        {last.error && <div className="longop-error">{last.error}</div>}
        {last.warning && <div className="hint">{last.warning}</div>}
        {(last.missing_secrets || []).length > 0 && <div className="hint">secrets not kept there: {last.missing_secrets.join(", ")}</div>}
      </div>}
      {on && <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
        <input className="txt" style={{ width: 160 }} aria-label="slug to confirm the handover" value={confirm} onChange={e => setConfirm(e.target.value)} placeholder={`type ${slug}`} />
        <button className="btn" style={small} disabled={busy || confirm !== slug} onClick={() => act(`/api/cousins/${slug}/standby/handover`, { confirm })}>hand over</button>
        <span className="hint">stops {slug} here and starts it there</span>
      </div>}
      <LongOpStatus slug={slug} kind="standby" />
      <LongOpStatus slug={slug} kind="handover" />
    </>}
    <SysNote msg={msg} />
    {kept && kept.mirrors.length > 0 && <div className="field" data-standby-mirrors="">
      <label>kept here for other machines</label>
      {kept.mirrors.map(row => row.error ? <div key={row.slug} className="longop-error">{row.slug}: {row.error}</div> : <div key={row.slug} style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center", fontSize: 12 }}>
        <b>{row.name}</b><span>from {row.source.host}, synced {fmtAgo(Date.now() / 1000 - row.synced_ts)}, framework {row.version}</span>
        {row.promoted && !row.promoted.done && <span className="pill">a promote began {row.promoted.at} and is not finished</span>}
        {row.promoted && row.promoted.done ? <span className="pill">promoted {row.promoted.at}</span>
          : <><button className="btn" style={small} onClick={() => promote(row, false)}>promote</button>
            {keptOp && keptOp.slug === row.slug && keptOp.status === "failed" && (keptOp.error || "").includes("--force") && <button className="btn" style={small} onClick={() => promote(row, true)}>the original is stopped: promote anyway</button>}</>}
      </div>)}
    </div>}
    {keptOp && <div data-standby-promote=""><StatePill state={keptOp.status} /> {keptOp.error || `${keptOp.slug}: ${keptOp.status === "done" ? "it lives here now" : "promoting"}`}
      {keptOp.result && keptOp.result.warning && <div className="longop-error">{keptOp.result.warning}</div>}</div>}
  </SysPanel>;
}

// ---- move a cousin: one file out, one file in ------------------------------------------

function SysMovePanel({ cousins }) {
  const local = (cousins || []).filter(c => !c.remote && c.type !== "remote").map(c => c.slug).sort();
  const [slug, setSlug] = React.useState("");
  const [dest, setDest] = React.useState("");
  const [secrets, setSecrets] = React.useState(false);
  const [pw, setPw] = React.useState("");
  const [msg, setMsg] = React.useState(null);
  const [op] = useLongOp(slug);
  const small = { fontSize: 10, padding: "2px 8px", minHeight: 18 };
  const write = async () => {
    const res = await sysSend("POST", `/api/cousins/${slug}/export`, { dest, ...(secrets ? { passphrase: pw } : {}) });
    setPw("");
    setMsg(res.ok ? { ok: true, text: `writing ${slug} into ${res.d.op.params.dest}` } : { ok: false, text: res.d.error || `HTTP ${res.status}` });
  };
  const done = op && op.kind === "export" && op.status === "done" && op.result;

  const [file, setFile] = React.useState("");
  const [about, setAbout] = React.useState(null);
  const [filePw, setFilePw] = React.useState("");
  const [start, setStart] = React.useState(false);
  const [inMsg, setInMsg] = React.useState(null);
  const [inOp, setInOp] = React.useState(null);
  const look = async () => {
    setInOp(null);
    const res = await sysSend("POST", "/api/system/import/look", { file });
    setAbout(res.ok ? res.d : null);
    setInMsg(res.ok ? null : { ok: false, text: res.d.error || `HTTP ${res.status}` });
  };
  const here = React.useRef(true);
  React.useEffect(() => () => { here.current = false; }, []);
  // until it ends or the page is left; ten failed answers in a row say so
  const follow = async (name, failed = 0) => {
    const d = await apiGet(`/api/system/import/${name}/op`);
    if (!here.current) return;
    if (d) setInOp(d.op);
    if (!d && failed >= 9) { setInMsg({ ok: false, text: "the console does not answer; look again later" }); return; }
    if (!d || (d.op && d.op.status === "running")) setTimeout(() => follow(name, d ? 0 : failed + 1), 1000);
  };
  const take = async () => {
    const res = await sysSend("POST", "/api/system/import", { file, start, ...(filePw ? { passphrase: filePw } : {}) });
    setFilePw("");
    if (!res.ok) { setInMsg({ ok: false, text: res.d.error || `HTTP ${res.status}` }); return; }
    setInMsg(null); setAbout(null); follow(about.slug);
  };
  return <SysPanel title="move a cousin" sub="cousin-export, cousin-import: a cousin and the framework as one file">
    <div className="field">
      <label>write a file</label>
      <select className="sel" aria-label="cousin to export" value={slug} onChange={e => { setSlug(e.target.value); setMsg(null); }}>
        <option value="">a cousin</option>
        {local.map(s => <option key={s} value={s}>{s}</option>)}
      </select>
      <input className="txt" aria-label="folder for the file" value={dest} onChange={e => setDest(e.target.value)} placeholder="/an/absolute/directory" />
      <span className="hint">The cousin keeps running. The file holds its memory and chat: keep it private. On the other machine: python3 &lt;file&gt;</span>
    </div>
    <label style={{ fontSize: 11 }}><input type="checkbox" checked={secrets} onChange={e => setSecrets(e.target.checked)} /> carry its secrets, encrypted</label>
    {secrets && <input className="txt" type="password" autoComplete="new-password" value={pw} onChange={e => setPw(e.target.value)} placeholder="passphrase (12 characters or more)" />}
    <div><button className="btn primary" style={small} disabled={!slug || !dest.trim() || (secrets && pw.length < 12)} onClick={write}>write the file</button></div>
    <SysNote msg={msg} />
    {slug && <LongOpStatus slug={slug} kind="export" />}
    {done && <ul className="hint" data-export-report="">{done.report.map(line => <li key={line}>{line}</li>)}</ul>}

    <div className="field">
      <label>take one in</label>
      <input className="txt" aria-label="file to import" value={file} onChange={e => { setFile(e.target.value); setAbout(null); }} placeholder="/path/on/this/machine/wren-....pyz" />
      <div><button className="btn" style={small} disabled={!file.trim()} onClick={look}>look</button></div>
    </div>
    {about && <div data-import-about="">
      <div style={{ fontSize: 12 }}><b>{about.name}</b> from {about.host}, {about.created_at}, framework {about.version}</div>
      {about.exists && <span className="pill red">this install already has a cousin {about.slug}</span>}
      {about.missing_secrets.length > 0 && <div className="hint">secrets not in the file: {about.missing_secrets.join(", ")}</div>}
      {about.secrets && <input className="txt" type="password" autoComplete="off" value={filePw} onChange={e => setFilePw(e.target.value)} placeholder="passphrase for its secrets (empty: leave them packed)" />}
      <label style={{ fontSize: 11, display: "block" }}><input type="checkbox" checked={start} onChange={e => setStart(e.target.checked)} /> start it now: the original is stopped, or gone</label>
      <button className="btn primary" style={small} disabled={about.exists} onClick={take}>import {about.slug}</button>
    </div>}
    <SysNote msg={inMsg} />
    {inOp && <div data-import-op="">
      <StatePill state={inOp.status} /> {inOp.error || (inOp.result && `${inOp.result.home}: ${inOp.result.state}`) || "importing"}
      {inOp.result && <ul className="hint">{inOp.result.notes.map(n => <li key={n}>{n}</li>)}
        {inOp.result.skills.length > 0 && <li>skills to approve here: {inOp.result.skills.join(", ")}</li>}</ul>}
    </div>}
  </SysPanel>;
}

// ---- harness [agent] defaults ---------------------------------------------------------

function SysAgentDefaultsPanel() {
  const [st, setSt] = React.useState(null);
  const [failed, setFailed] = React.useState(false);
  const [draft, setDraft] = React.useState({});
  const [msg, setMsg] = React.useState(null);
  const load = React.useCallback(async () => {
    const d = await apiGet("/api/system/agent-defaults");
    setFailed(!d);
    if (d) setSt(d);
    if (d) setDraft({
      default_model: d.values.default_model.source.startsWith("config") ? d.values.default_model.value : "",
      default_effort: d.values.default_effort.source.startsWith("config") ? d.values.default_effort.value : "",
      commit_attribution: d.values.commit_attribution.source.startsWith("config") ? String(d.values.commit_attribution.value) : "",
      thinking_display: d.values.thinking_display.source.startsWith("config") ? d.values.thinking_display.value : "",
      connectors: d.values.connectors.source.startsWith("config") ? String(d.values.connectors.value) : "",
      bundled_skills: d.values.bundled_skills.source.startsWith("config") ? String(d.values.bundled_skills.value) : "",
      tools_off: [].concat(d.values.tools_off.value || []).join(" "),
      background_commands_after_s: d.values.background_commands_after_s.source.startsWith("config") ? String(d.values.background_commands_after_s.value) : "",
      background_tools_after_s: d.values.background_tools_after_s.source.startsWith("config") ? String(d.values.background_tools_after_s.value) : ""
    });
  }, []);
  React.useEffect(() => { load(); }, [load]);
  if (!st) return <SysPanel title="agent defaults">{failed
    ? <SysNote msg={{ ok: false, text: "the console did not answer /api/system/agent-defaults" }} />
    : <span className="muted">loading...</span>}</SysPanel>;
  const save = async () => {
    // an emptied field is an explicit remove, never a null value
    const body = { remove: [] };
    if (draft.default_model) body.default_model = draft.default_model; else body.remove.push("default_model");
    if (draft.default_effort) body.default_effort = draft.default_effort; else body.remove.push("default_effort");
    if (draft.commit_attribution !== "") body.commit_attribution = draft.commit_attribution === "true";
    else body.remove.push("commit_attribution");
    if (draft.thinking_display) body.thinking_display = draft.thinking_display; else body.remove.push("thinking_display");
    for (const key of ["connectors", "bundled_skills"]) {
      if (draft[key] !== "") body[key] = draft[key] === "true"; else body.remove.push(key);
    }
    const off = draft.tools_off.split(/[\s,]+/).filter(Boolean);
    if (off.length) body.tools_off = off; else body.remove.push("tools_off");
    for (const key of ["background_commands_after_s", "background_tools_after_s"]) {
      if (draft[key] !== "") body[key] = Number(draft[key]); else body.remove.push(key);
    }
    const res = await sysSend("POST", "/api/system/agent-defaults", body);
    setMsg(res.ok ? { ok: true, text: "saved to config/harness.toml" } : { ok: false, text: res.d.error || `HTTP ${res.status}` });
    if (res.ok) load();
  };
  const src = (key) => <span className="hint">now {JSON.stringify(st.values[key].value)} · {st.values[key].source}</span>;
  return <SysPanel title="agent defaults" sub="config/harness.toml [agent], install-wide">
    {st.error && <SysNote msg={{ ok: false, text: st.error }} />}
    {!st.exists && <SysNote msg={{ ok: false, text: "config/harness.toml is absent: copy an example file first" }} />}
    <div className="field">
      <label>default_model</label>
      <input className="txt" list="sys-model-list" value={draft.default_model || ""}
             onChange={e => setDraft({ ...draft, default_model: e.target.value })} placeholder="unset" />
      <datalist id="sys-model-list">{(st.choices.models || []).map(m => <option key={m} value={m} />)}</datalist>
      {src("default_model")}
    </div>
    <div className="field">
      <label>default_effort</label>
      <select className="sel" value={draft.default_effort || ""} onChange={e => setDraft({ ...draft, default_effort: e.target.value })}>
        <option value="">unset</option>
        {st.choices.effort.map(e => <option key={e} value={e}>{e}</option>)}
      </select>
      {src("default_effort")}
    </div>
    <div className="field">
      <label>commit_attribution</label>
      <select className="sel" value={draft.commit_attribution} onChange={e => setDraft({ ...draft, commit_attribution: e.target.value })}>
        <option value="">unset (built-in: true)</option>
        <option value="true">true: the harness's own attribution</option>
        <option value="false">false: no injected attribution</option>
      </select>
      {src("commit_attribution")}
      <span className="hint">a cousin's own cousin.toml [agent] commit_attribution overrides this.</span>
    </div>
    <div className="field">
      <label>thinking_display</label>
      <select className="sel" value={draft.thinking_display || ""} onChange={e => setDraft({ ...draft, thinking_display: e.target.value })}>
        <option value="">unset (built-in: summarized)</option>
        {st.choices.thinking_display.map(t => <option key={t} value={t}>{t}</option>)}
      </select>
      {src("thinking_display")}
      <span className="hint">sdk cousins: summarized shows a summary of the reasoning, omitted only the notes between tool calls. The billing is the same. A cousin's own setting overrides this.</span>
    </div>
    <div className="field">
      <label>connectors</label>
      <select className="sel" value={draft.connectors} onChange={e => setDraft({ ...draft, connectors: e.target.value })}>
        <option value="">unset (built-in: true)</option>
        <option value="true">true: every sdk cousin gets its login's connectors</option>
        <option value="false">false: only a cousin that turns them on</option>
      </select>
      {src("connectors")}
      <span className="hint">sdk cousins: the claude.ai connectors (mail, calendar, drive). A cousin's own setting overrides this and the two below.</span>
    </div>
    <div className="field">
      <label>bundled_skills</label>
      <select className="sel" value={draft.bundled_skills} onChange={e => setDraft({ ...draft, bundled_skills: e.target.value })}>
        <option value="">unset (built-in: true)</option>
        <option value="true">true: the agent CLI's own skills load</option>
        <option value="false">false: only the cousin's skills load</option>
      </select>
      {src("bundled_skills")}
      <span className="hint">sdk cousins: turn these off together with the Workflow tool below. With that tool on, a session without them starts larger, not smaller.</span>
    </div>
    <div className="field">
      <label>tools_off</label>
      <input className="txt" value={draft.tools_off} placeholder="none, or names: Workflow ScheduleWakeup"
             onChange={e => setDraft({ ...draft, tools_off: e.target.value })} />
      {src("tools_off")}
      <span className="hint">sdk cousins: tools of the agent CLI a session starts without, by name. Every tool left in is read again on every call.</span>
    </div>
    {["background_commands_after_s", "background_tools_after_s"].map(key => <div className="field" key={key}>
      <label>{key}</label>
      <input className="txt" type="number" min="0" max="600" step="1" value={draft[key]} placeholder="unset (built-in: 30)"
             onChange={e => setDraft({ ...draft, [key]: e.target.value })} />
      {src(key)}
      <span className="hint">{key === "background_commands_after_s"
        ? "sdk cousins: a shell command still running after this many seconds moves to the background, so a message that waits gets through. 0 leaves it to the CLI, which moves one when its timeout runs out (two minutes, or what the command asks for). A cousin's own setting overrides this."
        : "the same for a call to an MCP tool, where 0 is never. Give a cousin whose tool waits on purpose 0 in its own settings."}</span>
    </div>)}
    <div><button className="btn primary" style={{ fontSize: 10, padding: "2px 8px", minHeight: 18 }} disabled={!st.exists} onClick={save}>save</button></div>
    <SysNote msg={msg} />
    <SysRestartOffer applies={st.applies} />
  </SysPanel>;
}

// ---- install config editors ------------------------------------------------------------

// fields: [{table, key, label, kind}] with kind str | url | num | int | bool | list.
function sysFieldToInput(kind, value) {
  if (value === null || value === undefined) return "";
  if (kind === "list") return (value || []).join(", ");
  return String(value);
}
// {value} or {remove: true} for an emptied field, or {error}: a number that
// does not parse is refused here, never sent as something that deletes the key.
function sysInputToValue(kind, text, label) {
  const t = String(text).trim();
  if (t === "") return { remove: true };
  if (kind === "num" || kind === "int") {
    const n = Number(t);
    if (!Number.isFinite(n)) return { error: `${label} is not a number` };
    if (kind === "int" && !Number.isInteger(n)) return { error: `${label} must be a whole number` };
    return { value: n };
  }
  if (kind === "bool") return { value: t === "true" };
  if (kind === "list") return { value: t.split(",").map(s => s.trim()).filter(Boolean) };
  return { value: t };
}

function SysTomlForm({ name, fields, values, onSaved, extraChanges }) {
  // Keyed on what the fields and values say, not on the objects: a parent
  // re-render hands in new arrays, and must not wipe what is being typed.
  const sig = JSON.stringify([fields, values]);
  const initial = React.useMemo(() => Object.fromEntries(fields.map(f => [f.label, sysFieldToInput(f.kind, values[f.label])])), [sig]);
  const [draft, setDraft] = React.useState(initial);
  const [msg, setMsg] = React.useState(null);
  React.useEffect(() => setDraft(initial), [initial]);
  const dirty = fields.filter(f => draft[f.label] !== initial[f.label]);
  const save = async () => {
    const changes = [];
    for (const f of dirty) {
      const v = sysInputToValue(f.kind, draft[f.label], f.label);
      if (v.error) { setMsg({ ok: false, text: v.error + "; nothing saved" }); return; }
      changes.push(v.remove ? { table: f.table, key: f.key, remove: true } : { table: f.table, key: f.key, value: v.value });
    }
    const res = await sysSend("POST", `/api/system/config/${name}`, { changes: changes.concat(extraChanges || []) });
    setMsg(res.ok ? { ok: true, text: "saved" } : { ok: false, text: res.d.error || `HTTP ${res.status}` });
    if (res.ok && onSaved) onSaved(res.d.file);
  };
  return <>
    <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: 10 }}>
      {fields.map(f => <div key={f.label} className="field">
        <label>{f.label}</label>
        {f.kind === "bool" ? (
          <select className="sel" value={draft[f.label]} onChange={e => setDraft({ ...draft, [f.label]: e.target.value })}>
            <option value="">unset</option><option value="true">true</option><option value="false">false</option>
          </select>
        ) : (
          <input className="txt" value={draft[f.label]} placeholder={f.placeholder || "unset"}
                 onChange={e => setDraft({ ...draft, [f.label]: e.target.value })} />
        )}
        {f.hint && <span className="hint">{f.hint}</span>}
      </div>)}
    </div>
    <div><button className="btn primary" style={{ fontSize: 10, padding: "2px 8px", minHeight: 18 }}
                 disabled={!dirty.length && !(extraChanges || []).length} onClick={save}>save</button></div>
    <SysNote msg={msg} />
  </>;
}

function SysFileHead({ file }) {
  return <div className="mono" style={{ fontSize: 11, color: "var(--fg-3)" }}>
    {file.path} · {file.exists ? "present" : "absent (saving creates it)"}
    {file.error && <div style={{ marginTop: 4 }}><Pill tone="red">error</Pill> {file.error}</div>}
  </div>;
}

function SysMediaKey({ k, target, kind, secret, clear }) {
  if (k.key && k.key.per_cousin) {
    const missing = k.key.missing || [];
    return <div className="field">
      <label>key (sent as Bearer): one file per cousin</label>
      <span className="hint mono">key_file = {k.key_file}</span>
      <span className="hint">
        <Pill tone={missing.length ? "amber" : "green"}>{k.key.present} of {k.key.total}</Pill>
        {" "}cousins have their key{missing.length ? `; missing: ${missing.join(", ")}` : ""}.
        Each key is written by whoever issues it, not here.
      </span>
    </div>;
  }
  return <div className="field">
    <label>key (sent as Bearer)</label>
    <SecretField status={k.key || { set: false }} placeholder={`paste the ${kind} provider key`}
                 onSubmit={v => secret(target, v)} hint={k.key_file ? `key_file = ${k.key_file}` : "stored under config/media-keys/"} />
    {k.key && k.key.error && <span className="hint">{k.key.error}</span>}
    {k.key_file && <div><SysConfirmButton label="clear key" onConfirm={() => clear(target)} /></div>}
  </div>;
}

function SysMediaEditor({ file, reload }) {
  const [msg, setMsg] = React.useState(null);
  const [newName, setNewName] = React.useState({});
  const fieldsFor = (kind, table) => [
    { table, key: "url", label: "url", kind: "url", placeholder: "http(s)://... (unset: off)" },
    { table, key: "model", label: "model", kind: "str" },
    { table, key: "timeout_s", label: "timeout_s", kind: "num", placeholder: kind === "transcribe" ? "300" : "120" },
  ].concat(kind === "transcribe" && table === kind ? [
    { table, key: "language", label: "language", kind: "str", placeholder: "auto (or da, en, it...)" },
    { table, key: "prompt", label: "prompt", kind: "str", hint: "words to expect: names, places" },
  ] : []);
  const secret = async (target, value) => {
    const res = await sysSend("POST", `/api/system/config/media/${target}/secret`, { value });
    setMsg(res.ok ? { ok: true, text: `${target} key saved` } : { ok: false, text: res.d.error || "refused" });
    reload();
  };
  const clear = async (target) => {
    const res = await sysSend("POST", `/api/system/config/media/${target}/secret/clear`);
    setMsg(res.ok ? { ok: true, text: `${target} key cleared` } : { ok: false, text: res.d.error || "refused" });
    reload();
  };
  const remove = async (table) => {
    const res = await sysSend("POST", "/api/system/config/media", { changes: [], remove_tables: [table] });
    setMsg(res.ok ? { ok: true, text: `[${table}] removed` } : { ok: false, text: res.d.error || "refused" });
    reload();
  };
  const NAME_RE = /^[a-z0-9][a-z0-9_-]{0,31}$/;
  return <SysPanel title="media" sub="config/media.toml: image, voice, video providers (a default, and named ones a cousin picks with --provider), and transcribe (speech to text for Telegram voice notes and chat voice messages)">
    <SysFileHead file={file} />
    <SysNote msg={msg} />
    {["image", "voice", "video", "transcribe"].map(kind => {
      const k = file.kinds[kind] || {};
      const named = k.providers || {};
      const typed = (newName[kind] || "").trim();
      return <div key={kind} style={{ borderTop: "1px solid var(--line-soft)", paddingTop: 8 }}>
        <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
          <span className="eyebrow">{kind}</span>
          <Pill tone={k.url ? "green" : "gray"}>{k.url ? "default on" : "default off"}</Pill>
          <span style={{ flex: 1 }} />
          {file.kinds[kind] && <SysConfirmButton label={`remove [${kind}]`} onConfirm={() => remove(kind)} />}
        </div>
        <SysTomlForm name="media" fields={fieldsFor(kind, kind)} values={k} onSaved={reload} />
        <SysMediaKey k={k} target={kind} kind={kind} secret={secret} clear={clear} />
        {kind !== "transcribe" && <div style={{ marginLeft: 12, display: "flex", flexDirection: "column", gap: 8 }}>
          {Object.keys(named).map(n => {
            const table = `${kind}.providers.${n}`;
            return <div key={n} data-media-provider={table} style={{ borderLeft: "2px solid var(--line-soft)", paddingLeft: 8 }}>
              <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
                <span className="mono" style={{ fontSize: 11 }}>{kind} --provider {n}</span>
                <span style={{ flex: 1 }} />
                <SysConfirmButton label={`remove [${table}]`} onConfirm={() => remove(table)} />
              </div>
              <SysTomlForm name="media" fields={fieldsFor(kind, table)} values={named[n]} onSaved={reload} />
              <SysMediaKey k={named[n]} target={table} kind={kind} secret={secret} clear={clear} />
            </div>;
          })}
          <div className="field">
            <label>add a named {kind} provider</label>
            <input className="txt" value={newName[kind] || ""} placeholder="a name, e.g. grok"
                   onChange={e => setNewName({ ...newName, [kind]: e.target.value })} />
            {typed && !NAME_RE.test(typed) && <span className="hint">a name is lowercase letters, digits, - or _</span>}
          </div>
          {typed && NAME_RE.test(typed) && !named[typed] &&
            <SysTomlForm name="media" fields={fieldsFor(kind, `${kind}.providers.${typed}`)} values={{}}
                         onSaved={() => { setNewName({ ...newName, [kind]: "" }); reload(); }} />}
        </div>}
      </div>;
    })}
    <SysRestartOffer applies={file.applies} restart={file.restart} />
  </SysPanel>;
}

const SYS_EMBEDDING_FIELDS = [
  { table: "", key: "url", label: "url", kind: "url", hint: "required: takes {model, prompt}, returns {embedding}" },
  { table: "", key: "model", label: "model", kind: "str" },
  { table: "", key: "timeout_s", label: "timeout_s", kind: "num", placeholder: "10" },
  { table: "", key: "chunk_chars", label: "chunk_chars", kind: "int", placeholder: "2000" },
  { table: "", key: "chunk_overlap", label: "chunk_overlap", kind: "int", placeholder: "200" },
  { table: "options", key: "num_thread", label: "options.num_thread", kind: "int" },
  { table: "recall", key: "min_chars", label: "recall.min_chars", kind: "int", placeholder: "24" },
  { table: "recall", key: "min_score", label: "recall.min_score", kind: "num", placeholder: "0.45" },
  { table: "recall", key: "top", label: "recall.top", kind: "int", placeholder: "3" },
];

const SYS_HIVE_FIELDS = [
  { table: "", key: "enabled", label: "enabled", kind: "bool" },
  { table: "", key: "public_url", label: "public_url", kind: "url", hint: "the queen as nodes reach it; required when enabled" },
  { table: "", key: "checkin_seconds", label: "checkin_seconds", kind: "int", placeholder: "60" },
  { table: "", key: "home_cousin", label: "home_cousin", kind: "str", hint: "the local cousin a node's tell-home reaches" },
];

function SysPlainTomlEditor({ title, sub, name, file, fields, reload }) {
  return <SysPanel title={title} sub={sub}>
    <SysFileHead file={file} />
    <SysTomlForm name={name} fields={fields} values={file.values || {}} onSaved={reload} />
    <SysRestartOffer applies={file.applies} restart={file.restart} />
  </SysPanel>;
}

const SYS_CONSOLE_TLS_FIELDS = [
  { table: "tls", key: "cert", label: "tls.cert", kind: "str", placeholder: ".secrets/console-tls/tls.crt", hint: "the PEM certificate chain, a path under the root" },
  { table: "tls", key: "key", label: "tls.key", kind: "str", placeholder: ".secrets/console-tls/tls.key", hint: "the PEM private key, a path under the root; never shown" },
  { table: "tls", key: "port", label: "tls.port", kind: "int", placeholder: "8443", hint: "the https listener's port" },
  { table: "tls", key: "redirect_http", label: "tls.redirect_http", kind: "bool", hint: "send plain http from other hosts to https (loopback stays plain)" },
];

function sysWhen(epoch) {
  return epoch ? new Date(epoch * 1000).toLocaleString() : "never";
}

// What the running console serves, from its certificate store: public
// facts of the certificate and the last reload, never key material.
function SysTlsRunning({ running }) {
  if (!running) {
    return <span className="hint">this console serves no https now: it reads [tls] when it starts</span>;
  }
  const days = running.not_after_epoch ? Math.floor((running.not_after_epoch * 1000 - Date.now()) / 86400000) : null;
  return <div className="field" data-tls-running>
    <label>serving now</label>
    <span className="mono" style={{ fontSize: 11 }}>
      {running.url} · {running.subject_cn || "(no common name)"}
      {(running.sans || []).length ? ` · names: ${running.sans.join(", ")}` : ""}
    </span>
    <span className="hint">
      <Pill tone={running.expired ? "red" : days !== null && days < 14 ? "amber" : "green"}>
        {running.expired ? "expired" : days !== null ? `${days} days left` : "expiry unknown"}</Pill>
      {" "}until {running.not_after || "?"}
      {running.self_signed ? " · self-signed: a browser warns unless it trusts it" : running.issuer_cn ? ` · issued by ${running.issuer_cn}` : ""}
    </span>
    <span className="hint">
      <Pill tone={running.key_matches === false ? "red" : "green"}>{running.key_matches === false ? "key does not match" : "key matches"}</Pill>
      {" "}loaded {sysWhen(running.loaded_at)} · checked {sysWhen(running.checked_at)} (every {running.poll_seconds} s, or on SIGHUP)
    </span>
    {running.error && <span className="hint"><Pill tone="red">not reloaded</Pill> {running.error}; the certificate above keeps serving</span>}
  </div>;
}

function SysConsoleTlsEditor({ file, reload }) {
  const [msg, setMsg] = React.useState(null);
  const remove = async () => {
    const res = await sysSend("POST", "/api/system/config/console", { changes: [], remove_tables: ["tls"] });
    setMsg(res.ok ? { ok: true, text: "[tls] removed: plain http only after the restart" } : { ok: false, text: res.d.error || "refused" });
    reload();
  };
  const has = Object.values(file.values || {}).some(v => v !== null && v !== undefined);
  return <SysPanel title="console https" sub="config/console.toml: the console's own https listener"
                   right={has && <SysConfirmButton label="remove [tls]" onConfirm={remove} />}>
    <SysFileHead file={file} />
    <SysTlsRunning running={file.running} />
    <SysNote msg={msg} />
    <SysTomlForm name="console" fields={SYS_CONSOLE_TLS_FIELDS} values={file.values || {}} onSaved={reload} />
    <span className="hint">A browser trusts only a certificate a public authority issued for the name it opens. Put the files in place before saving: a pair that does not load is refused.</span>
    <SysRestartOffer applies={file.applies} restart={file.restart} />
  </SysPanel>;
}

const SYS_PEER_FIELDS = (slug) => [
  { table: `peers.${slug}`, key: "url", label: "url", kind: "url", hint: "the peer's chat server or console base URL" },
  { table: `peers.${slug}`, key: "send_path", label: "send_path", kind: "str", placeholder: "/api/send (/peer/send with a token)" },
  { table: `peers.${slug}`, key: "name", label: "name", kind: "str", hint: "how its messages show here" },
  { table: `peers.${slug}`, key: "sender", label: "sender", kind: "str", hint: "the name that peer knows this install by" },
  { table: `peers.${slug}`, key: "reach", label: "reach", kind: "list", hint: "local cousins it may write to, comma separated" },
];

function SysPeersEditor({ file, reload }) {
  const [msg, setMsg] = React.useState(null);
  const [slug, setSlug] = React.useState("");
  const [url, setUrl] = React.useState("");
  const add = async () => {
    const res = await sysSend("POST", "/api/system/config/peers", { changes: [
      { table: `peers.${slug}`, key: "url", value: url }, { table: `peers.${slug}`, key: "reach", value: [] }] });
    setMsg(res.ok ? { ok: true, text: `${slug} added` } : { ok: false, text: res.d.error || "refused" });
    if (res.ok) { setSlug(""); setUrl(""); }
    reload();
  };
  const remove = async (s) => {
    const res = await sysSend("POST", "/api/system/config/peers", { changes: [], remove_tables: [`peers.${s}`] });
    setMsg(res.ok ? { ok: true, text: `${s} removed (its token files stay under config/peer-tokens/)` } : { ok: false, text: res.d.error || "refused" });
    reload();
  };
  const token = async (s, which, value) => {
    const res = await sysSend("POST", `/api/system/config/peers/${s}/secret`, { which, value });
    setMsg(res.ok ? { ok: true, text: `${s} ${which} token saved` } : { ok: false, text: res.d.error || "refused" });
    reload();
  };
  const clearToken = async (s, which) => {
    const res = await sysSend("POST", `/api/system/config/peers/${s}/secret/clear`, { which });
    setMsg(res.ok ? { ok: true, text: `${s} ${which} token cleared` } : { ok: false, text: res.d.error || "refused" });
    reload();
  };
  const small = { fontSize: 10, padding: "2px 8px", minHeight: 18 };
  return <SysPanel title="external peers" sub="config/external-peers.toml: cousins on another install">
    <SysFileHead file={file} />
    <SysNote msg={msg} />
    {Object.entries(file.peers || {}).map(([s, p]) => <div key={s} style={{ borderTop: "1px solid var(--line-soft)", paddingTop: 8 }}>
      <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
        <span className="eyebrow">{s}</span>
        {p.shadowed && <Pill tone="amber">a local cousin has this slug: the local one wins</Pill>}
        {p.unknown_reach.length > 0 && <Pill tone="amber">reach names no local cousin: {p.unknown_reach.join(", ")}</Pill>}
        <span style={{ flex: 1 }} />
        <SysConfirmButton label="remove peer" onConfirm={() => remove(s)} />
      </div>
      <SysTomlForm name="peers" fields={SYS_PEER_FIELDS(s)} values={p} onSaved={reload} />
      {[["outbound", "token", "token_file", "signs what this install sends it"],
        ["inbound", "inbound_token", "inbound_token_file", "checks what it sends to POST /peer/send"]].map(([which, stKey, fileKey, what]) =>
        <div key={which} className="field">
          <label>{which} token ({what})</label>
          <SecretField status={p[stKey] || { set: false }} placeholder={`paste the shared ${which} secret`}
                       onSubmit={v => token(s, which, v)} hint={p[fileKey] ? `${fileKey} = ${p[fileKey]}` : "stored under config/peer-tokens/"} />
          {p[stKey] && p[stKey].error && <span className="hint">{p[stKey].error}</span>}
          {p[fileKey] && <div><SysConfirmButton label={`clear ${which} token`} onConfirm={() => clearToken(s, which)} /></div>}
        </div>)}
    </div>)}
    <div style={{ display: "flex", gap: 8, flexWrap: "wrap", borderTop: "1px solid var(--line-soft)", paddingTop: 8 }}>
      <input className="txt" style={{ width: 140 }} value={slug} onChange={e => setSlug(e.target.value)} placeholder="peer slug" />
      <input className="txt" style={{ flex: "1 1 200px" }} value={url} onChange={e => setUrl(e.target.value)} placeholder="http://host:port" />
      <button className="btn primary" style={small} disabled={!slug || !url} onClick={add}>add peer</button>
    </div>
    <SysRestartOffer applies={file.applies} restart={file.restart} />
  </SysPanel>;
}

// A text file: its content, saved whole with the sha it was loaded at so a
// change made meanwhile is refused, backed up by the server first.
function SysTextFileEditor({ title, sub, file, route, reload, rows = 14, hint }) {
  const [text, setText] = React.useState(file.content);
  const [msg, setMsg] = React.useState(null);
  React.useEffect(() => setText(file.content), [file.content, file.sha]);
  const save = async () => {
    const res = await sysSend("POST", route, { content: text, base_sha: file.sha });
    setMsg(res.ok ? { ok: true, text: "saved" + (res.d.backup ? `; the old version is in ${res.d.backup}` : "") }
                  : { ok: false, text: res.d.error || `HTTP ${res.status}` });
    if (res.ok) reload();
  };
  return <SysPanel title={title} sub={sub}>
    <SysFileHead file={file} />
    {hint && <span className="hint" style={{ fontSize: 11, color: "var(--fg-3)" }}>{hint}</span>}
    <textarea className="txt code" rows={rows} value={text} onChange={e => setText(e.target.value)} spellCheck={false} />
    <div><SysConfirmButton label="save" tone="primary" disabled={text === file.content} onConfirm={save} /></div>
    <SysNote msg={msg} />
    <SysRestartOffer applies={file.applies} restart={file.restart} />
  </SysPanel>;
}

function SysAllowlistEditor({ file, reload }) {
  const [items, setItems] = React.useState(file.allow || []);
  const [add, setAdd] = React.useState("");
  const [msg, setMsg] = React.useState(null);
  const [saved, setSaved] = React.useState(null);
  React.useEffect(() => setItems(file.allow || []), [file.sha]);
  const save = async () => {
    const res = await sysSend("POST", "/api/system/allowlist", { allow: items, base_sha: file.sha });
    setMsg(res.ok ? { ok: true, text: "saved" } : { ok: false, text: res.d.error || `HTTP ${res.status}` });
    if (res.ok) { setSaved(res.d.restart); reload(); }
  };
  const small = { fontSize: 10, padding: "2px 8px", minHeight: 18 };
  const dirty = JSON.stringify(items) !== JSON.stringify(file.allow || []);
  return <SysPanel title="network allowlist" sub="config/net-allowlist.json: networks beyond loopback and the private ranges">
    <SysFileHead file={file} />
    <span className="hint mono" style={{ fontSize: 11, color: "var(--fg-3)" }}>
      always allowed: {file.builtin.join(", ")} · you are {file.client}; a list that would leave you out is refused
    </span>
    {items.map((cidr, i) => <div key={cidr + i} style={{ display: "flex", gap: 8, alignItems: "center" }}>
      <span className="mono" style={{ flex: 1 }}>{cidr}</span>
      <SysConfirmButton label="remove" onConfirm={() => setItems(items.filter((_, j) => j !== i))} />
    </div>)}
    <div style={{ display: "flex", gap: 8 }}>
      <input className="txt" style={{ width: 200 }} value={add} onChange={e => setAdd(e.target.value)} placeholder="100.64.0.0/10" />
      <button className="btn" style={small} disabled={!add.trim()} onClick={() => { setItems([...items, add.trim()]); setAdd(""); }}>add</button>
      <button className="btn primary" style={small} disabled={!dirty} onClick={save}>save</button>
    </div>
    <SysNote msg={msg} />
    <SysRestartOffer applies={file.applies} restart={saved || file.restart} />
  </SysPanel>;
}

function SysCommandsView({ commands }) {
  return <SysPanel title="agent and worker commands" sub="read-only: a command line is code execution; edit it on the host">
    {Object.entries(commands).map(([name, c]) => <div key={name} className="field">
      <label>{c.path}</label>
      {c.exists ? <pre className="mono" style={{ whiteSpace: "pre-wrap", wordBreak: "break-all", margin: 0, fontSize: 11 }}>{c.content}</pre>
                : <span className="hint">absent</span>}
    </div>)}
  </SysPanel>;
}

function SysConfigEditors() {
  const [cfg, setCfg] = React.useState(null);
  const [failed, setFailed] = React.useState(false);
  const load = React.useCallback(async () => {
    const d = await apiGet("/api/system/config");
    setFailed(!d);
    if (d) setCfg(d.files);
  }, []);
  React.useEffect(() => { load(); }, [load]);
  if (!cfg) return <SysPanel title="install config">{failed
    ? <SysNote msg={{ ok: false, text: "the console did not answer /api/system/config" }} />
    : <span className="muted">loading...</span>}</SysPanel>;
  return <>
    <SysMediaEditor file={cfg.media} reload={load} />
    <SysPlainTomlEditor title="embedding" sub="config/embedding.toml: the semantic leg of memory search"
                     name="embedding" file={cfg.embedding} fields={SYS_EMBEDDING_FIELDS} reload={load} />
    <SysPlainTomlEditor title="hive" sub="config/hive.toml: the console as the hive's queen"
                     name="hive" file={cfg.hive} fields={SYS_HIVE_FIELDS} reload={load} />
    {cfg.console && <SysConsoleTlsEditor file={cfg.console} reload={load} />}
    <SysPeersEditor file={cfg.peers} reload={load} />
    <SysOutboxPanel />
    <SysTextFileEditor title="outbound filter" sub="config/outbound-filter.json" file={cfg.outbound_filter}
                    route="/api/system/outbound-filter" reload={load}
                    hint='{"terms": [...], "protected": [...], "trusted_peers": [...], "surfaces": {"<surface>": {"add": [...]}}}' />
    <SysTextFileEditor title="law" sub="config/law.md: every cousin's boot packet" file={cfg.law}
                    route="/api/system/law" reload={load} rows={18} />
    <SysAllowlistEditor file={cfg.allowlist} reload={load} />
    <SysCommandsView commands={cfg.commands} />
  </>;
}

// ---- the view -------------------------------------------------------------------------

// The calls the runners logged as failed or odd (runner/tool_faults.py),
// across the host's cousins: counts by cousin and kind, then the newest rows.
function ToolFaultsPanel() {
  const [days, setDays] = React.useState(7);
  const [cousin, setCousin] = React.useState("");
  const [kind, setKind] = React.useState("");
  const [d, setD] = React.useState(null);
  const [read, setRead] = React.useState(false);
  React.useEffect(() => {
    const q = new URLSearchParams({ days });
    if (cousin) q.set("cousin", cousin);
    if (kind) q.set("kind", kind);
    let live = true;
    apiGet("/api/tool-faults?" + q).then(r => { if (live) { setD(r); setRead(true); } });
    return () => { live = false; };
  }, [days, cousin, kind]);
  const kinds = d ? d.kinds : [];
  const slugs = d ? Object.keys(d.totals).sort() : [];
  return <SysPanel title="tool faults" sub="failed or odd tool calls of the sdk cousins on this host"
                   right={<span style={{ display: "flex", gap: 6 }}>
                     <select className="sel-inline" value={days} onChange={e => setDays(Number(e.target.value))}>
                       {[1, 7, 30, 90].map(n => <option key={n} value={n}>{n} days</option>)}
                     </select>
                     <select className="sel-inline" value={cousin} onChange={e => setCousin(e.target.value)}>
                       <option value="">all cousins</option>
                       {(d ? d.cousins : []).map(s => <option key={s} value={s}>{s}</option>)}
                     </select>
                     <select className="sel-inline" value={kind} onChange={e => setKind(e.target.value)}>
                       <option value="">all kinds</option>
                       {kinds.map(k => <option key={k} value={k}>{k}</option>)}
                     </select>
                   </span>}>
    {!read ? <span className="muted" style={{ fontSize: 12 }}>reading</span>
      : !d ? <span className="muted" style={{ fontSize: 12 }}>could not read the log</span>
      : slugs.length === 0 ? <span className="muted" style={{ fontSize: 12 }}>none in the last {days} days</span> : <>
      <div className="table-scroll">
        <table className="data">
          <thead><tr><th>cousin</th>{kinds.map(k => <th key={k} className="num">{k}</th>)}</tr></thead>
          <tbody>{slugs.map(s => <tr key={s}>
            <td className="mono">{s}</td>
            {kinds.map(k => <td key={k} className="num">{d.totals[s][k] || 0}</td>)}
          </tr>)}</tbody>
        </table>
      </div>
      <div className="table-scroll">
        <table className="data">
          <thead><tr><th>when</th><th>cousin</th><th>agent</th><th>model</th><th>kind</th><th>tool</th><th>call</th></tr></thead>
          <tbody>{d.rows.map(row => <tr key={row.cousin + row.id + row.ts}>
            <td className="mono">{row.ts}</td>
            <td className="mono">{row.cousin}</td>
            <td>{row.agent}</td>
            <td className="mono">{row.model}</td>
            <td><Pill tone={row.kind === "failed" ? "gray" : "amber"}>{row.kind}</Pill></td>
            <td className="mono">{row.tool}</td>
            <td style={{ whiteSpace: "pre-wrap", wordBreak: "break-word" }}>{row.input}{row.seconds >= 60 ? ` (${row.seconds}s)` : ""}{row.error ? "\n" + row.error : ""}</td>
          </tr>)}</tbody>
        </table>
      </div>
      {d.matched > d.rows.length && <span className="muted" style={{ fontSize: 12 }}>newest {d.rows.length} of {d.matched}</span>}
    </>}
  </SysPanel>;
}

// The tabs, in order. Loops and Settings were sidebar views and Accounts a
// package view of its own until 3.57.0; a package adds a tab through
// the system.tabs slot (ui.jsx), as accounts.jsx does at order 40.
const SYSTEM_TABS = [
  { id: "services", label: "supervisor", order: 10 },
  { id: "loops", label: "loops", order: 20 },
  { id: "schedules", label: "schedules", order: 30 },
  { id: "faults", label: "tool faults", order: 35 },
  { id: "users", label: "users", order: 50 },
  { id: "agent", label: "agent defaults", order: 60 },
  { id: "config", label: "install config", order: 70 },
  { id: "backup", label: "backup", order: 80 },
  { id: "settings", label: "settings", order: 90 },
];
const SYS_TAB_KEY = "console_system_tab";

function systemTabs() {
  const extra = window.slotEntries ? slotEntries("system.tabs") : [];
  return SYSTEM_TABS.concat(extra.map(e => ({ id: e.id, label: e.label || e.id, order: e.order, entry: e })))
    .sort((a, b) => (a.order === b.order ? 0 : (a.order < b.order ? -1 : 1)));
}

// The tab a page opens on: ?tab= (an old ?view=loops lands here as
// ?view=system&tab=loops), else the last one picked, else the supervisor.
function startSystemTab() {
  const known = (t) => t && systemTabs().some(x => x.id === t);
  const asked = new URLSearchParams(window.location.search).get("tab");
  if (known(asked)) return asked;
  try {
    const last = localStorage.getItem(SYS_TAB_KEY);
    if (known(last)) return last;
  } catch (_e) { /* storage unavailable */ }
  return "services";
}

function SystemView({ cousins, sessionUser, onOpen, loops, auth, setAuth }) {
  const [tab, setTab] = React.useState(startSystemTab);
  // The tab is in the address too, so a reload (or the phone app reopening
  // its last page) comes back to it.
  const pick = (t) => {
    setTab(t);
    try { localStorage.setItem(SYS_TAB_KEY, t); } catch (_e) { /* ignore */ }
    const p = new URLSearchParams(window.location.search);
    p.set("tab", t);
    window.history.replaceState(window.history.state, "", window.location.pathname + "?" + p + window.location.hash);
  };
  // A shortcut (Ctrl/Cmd + 5 for loops, + 0 for settings) while System is open.
  React.useEffect(() => {
    const on = (e) => { if (e.detail) pick(e.detail); };
    window.addEventListener("fw-system-tab", on);
    return () => window.removeEventListener("fw-system-tab", on);
  }, []);
  const tabs = systemTabs();
  const slotTab = tabs.find(t => t.id === tab && t.entry);
  // a view with its own padding renders below the tab bar, not inside it
  const own = tab === "loops" || tab === "settings" || !!slotTab;
  return <>
    <div className="wrap-pad system-view" style={{ maxWidth: 1100, paddingBottom: own ? 0 : undefined }}>
      <div className="radio-row">
        {tabs.map(t => <button key={t.id} className={tab === t.id ? "sel" : ""} onClick={() => pick(t.id)}>{t.label}</button>)}
      </div>
      {tab === "services" && <SysSupervisorPanel />}
      {tab === "schedules" && <SchedulesPanel cousins={cousins} />}
      {tab === "faults" && <ToolFaultsPanel />}
      {tab === "users" && <SysUsersPanel />}
      {tab === "backup" && <><SysBackupPanel cousins={cousins} /><SysStandbyPanel cousins={cousins} /><SysMovePanel cousins={cousins} /></>}
      {tab === "agent" && <SysAgentDefaultsPanel />}
      {tab === "config" && <SysConfigEditors />}
    </div>
    {tab === "loops" && <LoopsView loops={loops || []} />}
    {tab === "settings" && <SettingsView auth={auth} setAuth={setAuth} />}
    {slotTab && (
      <SlotBoundary label={"system/" + slotTab.id}>
        <SlotEntry entry={slotTab.entry} props={{ cousins, sessionUser, onOpen }} />
      </SlotBoundary>
    )}
  </>;
}

registerView({ id: "system", label: "System", icon: I.host, order: 60, render: (props) => <SystemView {...props} /> });
registerSlot("inspector.panels", { id: "schedules", order: 40,
  render: ({ cousin }) => (cousin && !cousin.remote && cousin.type !== "remote") ? <SchedulesPanel slug={cousin.slug} /> : null });

Object.assign(window, { SystemView, SchedulesPanel });
