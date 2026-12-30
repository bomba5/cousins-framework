// Agent and cousin settings: this package's own file (index.html's package block).
// Its routes are cousin_lib/console/routes_agent.py (docs/reference/console-api.md,
// "Agent and cousin settings").
//
// Inspector (inspector.lane, props { cousin }):
//   AgentSettingsPanel   the lane's [agent] keys, as GET /api/cousins/<slug>/agent
//                        describes them (agent_settings.describe): kind read-only
//                        with "switch kind" (the window event fw-open-kind-switch,
//                        migrate.jsx's dialog), model, effort, account, auto_start and the
//                        hold, rollover, side sessions, the opencode keys, env_allow.
//   CousinSettingsPanel  name, peer_visible, the [memory] recall and review keys,
//                        [lifecycle] flip_at, [agent] commit_attribution, [skills]
//                        repos; [chat] and [session] read-only.
// Every value, choice and default comes from the server; nothing here lists the
// kinds, the accounts or the models. Every write answers restart_required, and
// AgentRestartOffer offers the fleet's restart route. An sdk model change is a
// long operation (one validating turn), shown with <LongOpStatus>.
// The chat header's effort select uses agentLaneReads to show itself only on a
// lane that reads effort.

// ---- pure helpers (the tests run this block under node) -------------------
// Whether a cousin on `lane` reads [agent] `key`. A runner kind reads what
// lane_keys (GET /api/spawn/options) lists for it; a lane that is not a runner
// kind there (the tmux-legacy lane, or none known) reads model and effort from
// [runtime], so both count as read.
function agentLaneReads(lane, key, laneKeys) {
  const keys = laneKeys || {};
  if (!lane || !Object.prototype.hasOwnProperty.call(keys, lane)) return key === "model" || key === "effort";
  return (keys[lane] || []).includes(key);
}

function agentSame(a, b) {
  return JSON.stringify(a) === JSON.stringify(b);
}

// The changes a draft makes against described settings: {key: value}, null to
// unset. [agent.sessions] sends only the kinds whose mode changed.
function agentChanges(settings, draft) {
  const out = {};
  for (const key of Object.keys(draft || {})) {
    const row = (settings || {})[key];
    if (!row || row.readonly) continue;
    const want = draft[key];
    if (key === "sessions") {
      const diff = {};
      for (const kind of Object.keys(want || {})) {
        if ((row.value || {})[kind] !== want[kind]) diff[kind] = want[kind];
      }
      if (Object.keys(diff).length) out.sessions = diff;
      continue;
    }
    if (want === null) { if (row.set) out[key] = null; continue; }
    if (!agentSame(want, row.value)) out[key] = want;
  }
  return out;
}

// What a field shows: the draft's value, else the file's. Where the draft
// unsets it, a checkbox or a list (neither can be blank) shows the default it
// goes back to; a text or a number stays blank, to be typed into.
function agentShown(row, draft, key) {
  if (!(key in draft)) return (row || {}).value;
  if (draft[key] !== null || !row) return draft[key];
  return ["bool", "env_list", "tool_list"].includes(row.type) ? row.default : null;
}

// A variable name list typed as text: split on commas and white space.
function agentEnvList(text) {
  return String(text || "").split(/[\s,]+/).filter(Boolean);
}

// Why a name cannot go in env_allow (null when it can): not a variable name,
// or one the pane's hard deny takes (the server also refuses credential names).
function agentEnvProblem(name, denyPrefixes) {
  if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(name)) return name + " is not a variable name";
  const hit = (denyPrefixes || []).find(p => name.startsWith(p));
  if (hit) return name + ": " + hit + "* never reaches the pane (the hard deny)";
  return null;
}

// A tool's name as config.check_cli_extra takes it; the server checks again.
function agentToolProblem(name) {
  if (!/^[A-Za-z][A-Za-z0-9_-]*$/.test(name)) return name + " is not a tool name";
  if (name === "mcp__cousin" || name.startsWith("mcp__cousin__")) return name + " is the framework's own, and a cousin needs it";
  return null;
}

// A client-side hint for a model under the lane's model_rule (describe()'s;
// the server stays the authority), and for one the account's own fetched
// list does not hold (said, never refused: a list can lag a new model).
function agentModelProblem(rule, value, row) {
  if (!value) return null;
  if (/\s/.test(value)) return "one word, no spaces";
  if (rule && rule.provider_model && !/^[^/]+\/.+/.test(value)) return "\"<provider>/<model>\"";
  const listed = (row && row.suggestions_from === "account" && row.suggestions) || [];
  if (listed.length && !listed.includes(value)) return "not in the account's model list";
  return null;
}

// Whether a long operation is the one this panel started and has ended.
function agentOpSettled(op, id) {
  return !!(op && id && op.id === id && op.status !== "running");
}

// What a poll's answer (GET .../op) says of the op this panel waits for: the
// op once it ended, null while it runs. An answer without it (the console
// restarted, or a newer op took its place) ends the wait too, as failed with
// the outcome unknown: it never comes back. Only a poll can say so; the op
// the page holds may be from before the wait.
function agentOpPolled(d, id) {
  if (!d || !id) return null;
  if (!d.op || d.op.id !== id)
    return { id, status: "failed", error: "the check did not report back;"
      + " look at the value before you save again" };
  return agentOpSettled(d.op, id) ? d.op : null;
}

// The changes a draft makes against GET .../settings fields ("table.key").
function cousinSettingChanges(fields, draft) {
  const out = {};
  for (const name of Object.keys(draft || {})) {
    const row = (fields || {})[name];
    if (!row) continue;
    const want = draft[name];
    if (want === null) { if (row.set) out[name] = null; continue; }
    if (!agentSame(want, row.value)) out[name] = want;
  }
  return out;
}

// A repository list with `repo` turned on or off, in the order of `choices`.
function cousinRepoToggle(choices, chosen, repo, on) {
  return (choices || []).filter(r => (r === repo ? on : (chosen || []).includes(r)));
}

function flipAtProblem(value) {
  if (value === "" || value === "never") return null;
  const m = /^(\d{1,2}):(\d{2})$/.exec(value);
  if (!m || Number(m[1]) > 23 || Number(m[2]) > 59) return "\"HH:MM\" or \"never\"";
  return null;
}
// ---- end pure helpers -------------------------------------------------------

const agentSmall = { fontSize: 10, padding: "2px 8px", minHeight: 18 };
const agentMono = { fontFamily: "var(--mono)", fontSize: 11 };
const agentHint = { fontSize: 10, color: "var(--fg-3)", lineHeight: 1.5 };
const agentErr = { fontFamily: "var(--mono)", fontSize: 10, color: "var(--red)", whiteSpace: "pre-wrap" };

// [agent] env_secrets' values: one write-only box per name (the draft list's,
// then any value file no name lists, which can be removed). A value is
// written at once (POST .../env-secrets/<NAME>), before the list is saved:
// the server refuses a listed name with no value file.
function AgentEnvSecrets({ slug, names, secrets, disabled, onChanged }) {
  const [msg, setMsg] = React.useState(null);
  const known = secrets || {};
  const listed = [].concat(names || []);
  const extra = Object.keys(known).filter(n => !listed.includes(n));
  const save = async (name, value) => {
    setMsg(null);
    try {
      const { r, d } = await apiSend("POST", `/api/cousins/${slug}/env-secrets/${encodeURIComponent(name)}`, { value });
      if (!r.ok || !d.ok) throw new Error(d.error || `HTTP ${r.status}`);
      setMsg({ ok: true, text: name + " saved" + (d.listed ? "; restart the cousin to use it" : "; save the list to use it") });
    } catch (e) { setMsg({ ok: false, text: String(e.message || e) }); }
    onChanged();
  };
  const remove = async (name) => {
    setMsg(null);
    try {
      const { r, d } = await apiSend("DELETE", `/api/cousins/${slug}/env-secrets/${encodeURIComponent(name)}`);
      if (!r.ok || !d.ok) throw new Error(d.error || `HTTP ${r.status}`);
    } catch (e) { setMsg({ ok: false, text: String(e.message || e) }); }
    onChanged();
  };
  if (!listed.length && !extra.length) return null;
  return (
    <div data-env-secrets style={{ display: "flex", flexDirection: "column", gap: 4 }}>
      {listed.map(n => (
        <div key={n} style={{ display: "flex", flexDirection: "column", gap: 2 }}>
          <span style={agentMono}>{n}</span>
          <SecretField status={known[n] || { set: false }} disabled={disabled}
                       placeholder={`paste the value of ${n}`} onSubmit={v => save(n, v)} />
          {known[n] && known[n].error && <span style={agentErr}>{known[n].error}</span>}
        </div>
      ))}
      {extra.map(n => (
        <div key={n} style={{ display: "flex", gap: 6, alignItems: "center" }}>
          <span style={agentHint}>{n}: a value file no name lists</span>
          <button className="btn ghost" style={agentSmall} disabled={disabled} onClick={() => remove(n)}>remove</button>
        </div>
      ))}
      {msg && <span style={msg.ok ? agentHint : agentErr}>{msg.text}</span>}
    </div>
  );
}

// Ask migrate.jsx's kind-switch dialog to open for this cousin.
function openKindSwitch(slug) {
  window.dispatchEvent(new CustomEvent("fw-open-kind-switch", { detail: { slug } }));
}

// "applies at the next start" and, on a running cousin, the fleet's restart
// route (a second click confirms).
function AgentRestartOffer({ cousin, note }) {
  const [confirm, setConfirm] = React.useState(false);
  const [busy, setBusy] = React.useState(false);
  const [msg, setMsg] = React.useState(null);
  React.useEffect(() => {
    if (!confirm) return;
    const t = setTimeout(() => setConfirm(false), 4000);
    return () => clearTimeout(t);
  }, [confirm]);
  const restart = async () => {
    if (!confirm) { setConfirm(true); return; }
    setConfirm(false); setBusy(true); setMsg(null);
    try {
      const { r, d } = await apiSend("POST", `/api/cousins/${cousin.slug}/restart`);
      if (!r.ok || d.ok === false) throw new Error(d.error || (d.start && d.start.error) || `HTTP ${r.status}`);
      setMsg({ ok: true, text: r.status === 202 ? "restarting: the runner stops, then starts again" : "restarted" });
    } catch (e) {
      setMsg({ ok: false, text: "restart failed: " + String(e.message || e) });
    } finally {
      setBusy(false);
    }
  };
  return (
    <div data-agent-restart style={{ display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
      <Pill tone="amber">saved</Pill>
      <span style={agentHint}>{note || "restart to apply: the running cousin keeps what it started with"}</span>
      {cousin.status === "running" && (
        <button className="btn" style={agentSmall} disabled={busy} onClick={restart}
                title="POST /api/cousins/<slug>/restart: stop, then start on the new settings">
          {busy ? "restarting..." : confirm ? "click again to restart" : "restart now"}
        </button>
      )}
      {cousin.status !== "running" && <span style={agentHint}>the cousin is stopped: its next start uses it</span>}
      {msg && <span style={{ ...agentErr, color: msg.ok ? "var(--green)" : "var(--red)" }}>{msg.text}</span>}
    </div>
  );
}

// A list of names (variables, tools): one pill each and an add box; `problem`
// says why a name is refused. A file can hold a plain string where the list
// belongs: it shows as one name, beside the server's reason.
function AgentEnvList({ value, onChange, disabled, denyPrefixes, problem }) {
  const [draft, setDraft] = React.useState("");
  const [err, setErr] = React.useState(null);
  const items = [].concat(value || []);
  const add = () => {
    const names = agentEnvList(draft);
    for (const n of names) {
      const why = problem ? problem(n) : agentEnvProblem(n, denyPrefixes);
      if (why) { setErr(why); return; }
    }
    setErr(null); setDraft("");
    onChange(items.concat(names.filter(n => !items.includes(n))));
  };
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
      <div style={{ display: "flex", gap: 4, flexWrap: "wrap" }}>
        {items.map(n => (
          <span key={n} className="pill gray"
                style={{ display: "inline-flex", gap: 4, alignItems: "center", textTransform: "none" }}>
            {n}
            <button className="btn ghost" style={{ ...agentSmall, padding: "0 4px" }} disabled={disabled}
                    onClick={() => onChange(items.filter(x => x !== n))}>×</button>
          </span>
        ))}
        {!items.length && <span style={agentHint}>none</span>}
      </div>
      <div style={{ display: "flex", gap: 4 }}>
        <input className="txt" value={draft} disabled={disabled} placeholder="NAME" style={{ width: 160 }}
               onChange={e => setDraft(e.target.value)}
               onKeyDown={e => { if (e.key === "Enter") { e.preventDefault(); add(); } }} />
        <button className="btn ghost" style={agentSmall} disabled={disabled || !draft.trim()} onClick={add}>add</button>
      </div>
      {err && <span style={agentErr}>{err}</span>}
    </div>
  );
}

// One [agent] key's editor, by the type describe() gives it.
function AgentField({ name, row, rule, value, onChange, disabled }) {
  const listId = `agent-${name}-suggestions`;
  if (row.readonly) {
    return <span style={agentMono}>{row.value == null || row.value === "" ? "-" : String(row.value)}</span>;
  }
  switch (row.type) {
    case "bool":
      return (
        <label style={{ display: "inline-flex", gap: 6, alignItems: "center" }}>
          <input type="checkbox" checked={!!value} disabled={disabled} onChange={e => onChange(e.target.checked)} />
          <span style={agentMono}>{value ? "true" : "false"}</span>
        </label>
      );
    case "percent":
    case "tokens":
      return (
        <input className="txt" type="number" min={row.min} max={row.max} disabled={disabled}
               step={row.type === "tokens" ? 1000 : 1}
               value={value ?? ""} style={{ width: 90 }}
               onChange={e => onChange(e.target.value === "" ? null : Number(e.target.value))} />
      );
    case "seconds":
      // 0 is off; a value between 0 and the smallest one is refused by the route
      return (
        <input className="txt" type="number" min={row.min} max={row.max} step="1" disabled={disabled}
               value={value ?? ""} style={{ width: 90 }}
               onChange={e => onChange(e.target.value === "" ? null : Number(e.target.value))} />
      );
    case "usd":
      // US dollars a UTC day, 0 is off; a negative value is refused by the route
      return (
        <input className="txt" type="number" min="0" step="0.01" disabled={disabled}
               value={value ?? ""} style={{ width: 90 }}
               onChange={e => onChange(e.target.value === "" ? null : Number(e.target.value))} />
      );
    case "effort":
    case "choice":
    case "account": {
      const choices = row.choices || [];
      return (
        <select className="sel" value={value ?? ""} disabled={disabled} onChange={e => onChange(e.target.value)}>
          {value != null && !choices.includes(value) && <option value={value}>{value} (not on this lane)</option>}
          {value == null && <option value="">{row.type === "effort" ? "the runner's default" : "-"}</option>}
          {choices.map(ch => <option key={ch} value={ch}>{ch}</option>)}
        </select>
      );
    }
    case "model": {
      const problem = agentModelProblem(rule, value || "", row);
      return (
        <div style={{ display: "flex", flexDirection: "column", gap: 2 }}>
          <input className="txt" value={value ?? ""} disabled={disabled} list={listId}
                 placeholder={(rule && rule.placeholder) || ""}
                 style={{ width: "100%", fontFamily: "var(--mono)" }}
                 onChange={e => onChange(e.target.value === "" ? null : e.target.value)} />
          {(row.suggestions || []).length > 0 && (
            <datalist id={listId}>{row.suggestions.map(m => <option key={m} value={m} />)}</datalist>
          )}
          {problem && <span style={agentHint}>{problem}</span>}
        </div>
      );
    }
    case "sessions": {
      const modes = value || {};
      return (
        <div style={{ display: "grid", gridTemplateColumns: "auto 1fr", gap: "2px 8px", alignItems: "center" }}>
          {(row.kinds || []).map(kind => {
            const fixed = (row.always_primary || []).includes(kind);
            return (
              <React.Fragment key={kind}>
                <span style={agentMono}>{kind}</span>
                <select className="sel" value={modes[kind] || "primary"} disabled={disabled || fixed}
                        title={fixed ? `${kind} threads belong to the primary session, which holds the generation` : undefined}
                        onChange={e => onChange(Object.assign({}, modes, { [kind]: e.target.value }))}>
                  {(row.choices || []).map(m => <option key={m} value={m}>{m}{fixed ? " (always)" : ""}</option>)}
                </select>
              </React.Fragment>
            );
          })}
        </div>
      );
    }
    case "time":
      return (
        <input className="txt" type="time" value={value ?? ""} disabled={disabled} style={{ width: 110 }}
               onChange={e => onChange(e.target.value === "" ? null : e.target.value)} />
      );
    case "env_list":
      return <AgentEnvList value={value} onChange={onChange} disabled={disabled} denyPrefixes={row.deny_prefixes} />;
    case "tool_list":
      return <AgentEnvList value={value} onChange={onChange} disabled={disabled} problem={agentToolProblem} />;
    default:
      return (
        <input className="txt" value={value ?? ""} disabled={disabled} style={{ width: "100%" }}
               onChange={e => onChange(e.target.value === "" ? null : e.target.value)} />
      );
  }
}

function AgentSettingsPanel({ cousin }) {
  const c = cousin;
  const [data, setData] = React.useState(null);
  const [loadErr, setLoadErr] = React.useState(null);
  const [draft, setDraft] = React.useState({});
  const [errors, setErrors] = React.useState({});
  const [msg, setMsg] = React.useState(null);
  const [busy, setBusy] = React.useState(false);
  const [saved, setSaved] = React.useState(false);
  // the id of the agent-settings op this panel started (an sdk model change),
  // so an earlier op that already ended is never read as this one
  const [waitOp, setWaitOp] = React.useState(null);
  const [op] = useLongOp(c.remote ? null : c.slug);
  const load = React.useCallback(async () => {
    const d = await apiGet(`/api/cousins/${c.slug}/agent`);
    if (!d) { setLoadErr("could not read the agent settings"); return; }
    setLoadErr(null); setData(d);
  }, [c.slug]);
  React.useEffect(() => {
    setData(null); setDraft({}); setErrors({}); setMsg(null); setSaved(false); setWaitOp(null); setBusy(false);
    if (!c.remote) load();
  }, [c.slug, load]);
  // the fleet refresh (a kind switch, a stop's hold, a change from the chat
  // header or the CLI) reloads what the panel shows; a draft is kept
  React.useEffect(() => {
    if (!c.remote && data) load();
  }, [c.lane, c.held, c.effort, c.model, c.account, c.autoStart]);
  // opening the panel can start a fetch of the account's model list in the
  // background (a stale one); when a fetch ends, the suggestions are re-read
  // so the panel never offers the list from before it. A draft is kept.
  React.useEffect(() => {
    if (c.remote) return;
    const on = (e) => { if ((e.detail || {}).what === "models") load(); };
    window.addEventListener("fw-accounts-change", on);
    return () => window.removeEventListener("fw-accounts-change", on);
  }, [c.remote, load]);
  const settle = React.useCallback((done) => {
    setWaitOp(null); setBusy(false);
    if (done.status === "done") {
      const r = done.result || {};
      setDraft({});
      setSaved(!!r.restart_required);
      setMsg(r.note ? { ok: true, text: r.note } : (r.changed && !r.changed.length ? { ok: true, text: "nothing changed" } : null));
    } else {
      const r = done.result || {};
      setErrors(r.errors || { changes: done.error });
    }
    load();
  }, [load]);
  React.useEffect(() => {
    if (agentOpSettled(op, waitOp)) settle(op);
  }, [op, waitOp, settle]);
  // a missed cousin-op event: poll the op until it ends
  React.useEffect(() => {
    if (!waitOp) return;
    let live = true;        // a poll still under way when the wait ends says nothing
    const t = setInterval(async () => {
      const d = await apiGet(`/api/cousins/${c.slug}/op`);
      const ended = agentOpPolled(d, waitOp);
      if (live && ended) settle(ended);
    }, 3000);
    return () => { live = false; clearInterval(t); };
  }, [waitOp, c.slug, settle]);
  if (c.remote) return null;
  if (!data) return <div style={{ ...agentMono, color: "var(--fg-3)" }}>{loadErr || "loading agent settings..."}</div>;

  const s = data.settings || {};
  const legacy = data.lane === data.tmux_lane;
  const valueOf = (key) => agentShown(s[key], draft, key);
  const set = (key, v) => { setDraft(d => Object.assign({}, d, { [key]: v })); setSaved(false); setMsg(null); };
  const changes = agentChanges(s, draft);
  const dirty = Object.keys(changes).length > 0;
  const turns = data.model_change_spends_turn && typeof changes.model === "string" && changes.model;

  const save = async () => {
    if (!dirty || busy) return;
    setBusy(true); setErrors({}); setMsg(null); setSaved(false);
    try {
      const { r, d } = await apiSend("POST", `/api/cousins/${c.slug}/agent`, { changes });
      if (r.status === 202 && d.op) { setWaitOp(d.op.id); return; }
      if (r.status === 400 && d.errors) { setErrors(d.errors); setBusy(false); return; }
      if (!r.ok || !d.ok) throw new Error(d.error || `HTTP ${r.status}`);
      setDraft({});
      if (d.agent) setData(Object.assign({ slug: c.slug }, d.agent));
      setSaved(!!d.restart_required);
      if (d.note) setMsg({ ok: true, text: d.note });
      else if (!d.changed.length) setMsg({ ok: true, text: "nothing changed" });
      setBusy(false);
    } catch (e) {
      setMsg({ ok: false, text: String(e.message || e) });
      setBusy(false);
      load();
    }
  };
  // commit_attribution is edited in cousin settings, beside its install default
  const order = Object.keys(s).filter(k => k !== "runner" && k !== "api_key_file" && k !== "commit_attribution");
  return (
    <>
      <SectionLabel style={{ marginTop: 20 }}>agent</SectionLabel>
      <div data-agent-settings style={{ display: "flex", flexDirection: "column", gap: 8 }}>
        <div style={{ display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
          <span style={agentHint}>kind</span>
          <Pill tone={legacy ? "gray" : "cyan"}>{data.lane}</Pill>
          {data.held && (
            <span title="a stop wrote run/held: the supervisor keeps the runner down until its next start">
              <Pill tone="amber">held</Pill>
            </span>
          )}
          <button className="btn ghost" style={agentSmall} onClick={() => openKindSwitch(c.slug)}
                  title="switch this cousin to another kind (a migration)">switch kind</button>
        </div>
        {legacy && (
          <span style={agentHint}>
            the {data.lane} lane has no [agent] settings: its model, effort and auth mode are the
            identity rows above ([runtime]). Switch kind to run it on a runner.
          </span>
        )}
        {s.api_key_file && (
          <div style={{ ...agentMono, fontSize: 10, color: "var(--amber)" }} data-api-key-file>
            [agent] api_key_file is deprecated: move the key to an account (config/accounts.toml)
          </div>
        )}
        {!legacy && (
          <dl className="kv" style={{ gridTemplateColumns: "110px 1fr" }}>
            {order.map(key => {
              const row = s[key];
              const err = errors[key] || (data.errors || {})[key];
              return (
                <React.Fragment key={key}>
                  <dt title={row.hint}>{key.replace(/_/g, " ")}</dt>
                  <dd style={{ display: "flex", flexDirection: "column", gap: 3 }}>
                    <AgentField name={key} row={row} rule={data.model_rule} value={valueOf(key)}
                                onChange={v => set(key, v)} disabled={busy} />
                    {key === "env_allow" && row.base && (
                      <span style={agentHint}>
                        always passed: {row.base.join(" ")}; never passed (the hard deny, it wins):
                        {" "}{(row.deny_prefixes || []).map(p => p + "*").join(" ")} and credential names
                      </span>
                    )}
                    {key === "env_secrets" && (
                      <AgentEnvSecrets slug={c.slug} names={valueOf(key)} secrets={row.secrets}
                                       disabled={busy} onChanged={load} />
                    )}
                    {key === "auto_start" && (
                      <span style={agentHint}>the supervisor starts it with itself; false keeps it down until started</span>
                    )}
                    {row.hint && key !== "auto_start" && <span style={agentHint}>{row.hint}</span>}
                    {row.set && !row.readonly && !(key in draft && draft[key] === null) && key !== "sessions" && (
                      <button className="btn ghost" style={{ ...agentSmall, alignSelf: "flex-start" }} disabled={busy}
                              onClick={() => set(key, null)}
                              title="remove the key from cousin.toml: the default applies">unset (default {row.default == null || (Array.isArray(row.default) && !row.default.length) ? "none" : String(row.default)})</button>
                    )}
                    {err && <span style={agentErr}>{err}</span>}
                  </dd>
                </React.Fragment>
              );
            })}
          </dl>
        )}
        {!legacy && (
          <div style={{ display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
            <button className="btn primary" style={agentSmall} disabled={!dirty || busy} onClick={save}>
              {busy ? (waitOp ? "validating..." : "saving...") : turns ? "save · validates the model (one turn)" : "save"}
            </button>
            {dirty && <button className="btn ghost" style={agentSmall} disabled={busy}
                              onClick={() => { setDraft({}); setErrors({}); }}>discard</button>}
            {turns && <span style={agentHint}>a new model on this kind is checked with one smallest turn on the account being written, before it is written</span>}
          </div>
        )}
        {errors.changes && <span style={agentErr}>{errors.changes}</span>}
        {waitOp && <LongOpStatus slug={c.slug} kind="agent-settings" />}
        {msg && <span style={{ ...agentErr, color: msg.ok ? "var(--fg-2)" : "var(--red)" }}>{msg.text}</span>}
        {saved && <AgentRestartOffer cousin={c} />}
      </div>
    </>
  );
}

// ---- the app an embedded cousin runs in -----------------------------------------------
// (docs/reference/runners.md, "The embedded kind"): who holds it now, the key
// an app opens it with (shown once, when it is made), and the program to run.

function EmbedPanel({ cousin }) {
  const c = cousin;
  const [data, setData] = React.useState(null);
  const [made, setMade] = React.useState(null);
  const [asking, setAsking] = React.useState(false);
  const [error, setError] = React.useState(null);
  const small = { fontSize: 10, padding: "2px 8px", minHeight: 18 };
  const note = { fontSize: 11, color: "var(--fg-2)" };
  const load = React.useCallback(async () => {
    const d = await apiGet(`/api/cousins/${c.slug}/embed`);
    if (d) setData(d);
  }, [c.slug]);
  React.useEffect(() => {
    setData(null); setMade(null); setAsking(false); setError(null);
    load();
    const timer = setInterval(load, 5000);
    return () => clearInterval(timer);
  }, [c.slug, load]);
  if (!data) return null;
  const send = async (method, body) => {
    const { r, d } = await apiSend(method, `/api/cousins/${c.slug}/embed/key`, body);
    setAsking(false);
    setError(r.ok ? null : d.error || `HTTP ${r.status}`);
    setMade(r.ok && d.key ? d : null);
    load();
  };
  const app = data.app;
  return (
    <div data-embed-panel="">
      <SectionLabel style={{ marginTop: 20 }}>app</SectionLabel>
      <div style={{ display: "flex", flexDirection: "column", gap: 8, fontSize: 12 }}>
        <span style={note}>the program that holds this cousin's model</span>
        <div data-embed-state="">
          {!app ? <><Pill tone="gray">stopped</Pill> the runner is not running</>
            : app.connected ? <><Pill tone="green">connected</Pill> {app.app}, connected {fmtAgo(Date.now() / 1000 - app.since)}{app.turn ? " · in a turn" : ""}</>
            : <><Pill tone="amber">no app</Pill> {app.waiting ? `${app.waiting} message${app.waiting === 1 ? "" : "s"} waiting` : "messages wait until one connects"}</>}
        </div>
        {!data.hive && <div style={note}>apps connect through the hive, which is off: turn it on in config/hive.toml</div>}
        {data.hive && <>
          <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
            {!data.key && <button className="btn primary" style={small} onClick={() => send("POST", {})}>make a key</button>}
            {data.key && !asking && <button className="btn" style={small} onClick={() => setAsking(true)}>change the key</button>}
            {asking && <>
              <span>the app using the key now is cut off:</span>
              <button className="btn" style={small} onClick={() => send("POST", { replace: true })}>make a new key</button>
              <button className="btn" style={small} onClick={() => send("DELETE", {})}>remove the key</button>
              <button className="btn" style={small} onClick={() => setAsking(false)}>keep it</button>
            </>}
            <a className="btn" style={small} href="/api/embed/client" download="cousin_embed.py">the program</a>
          </div>
          {made && <div data-embed-key="" style={{ display: "flex", flexDirection: "column", gap: 6 }}>
            <span style={note}>shown this once; save it on the app's machine in a file only you can read, here cousin.token</span>
            <code style={{ overflowWrap: "anywhere", userSelect: "all" }}>{made.key}</code>
            <span style={note}>then, with Claude logged in there:</span>
            <code style={{ overflowWrap: "anywhere", userSelect: "all" }}>{made.command}</code>
          </div>}
        </>}
        {error && <div className="longop-error">{error}</div>}
      </div>
    </div>
  );
}

registerSlot("inspector.panels", { id: "embed", order: 15,
  render: ({ cousin }) => (cousin && !cousin.remote && cousin.lane === "embedded") ? <EmbedPanel cousin={cousin} /> : null });

const COUSIN_SETTING_LABELS = {
  "cousin.name": "name", "cousin.peer_visible": "peer visible",
  "memory.proactive_recall": "recall lines", "memory.recall_keyword_only": "keyword recall",
  "memory.review_batch": "review batch", "memory.review_model": "review model",
  "lifecycle.flip_at": "flip at", "agent.commit_attribution": "commit attribution",
  "skills.repos": "skill repos", "plain_language.reply": "plain language",
};

function CousinSettingsPanel({ cousin }) {
  const c = cousin;
  const [data, setData] = React.useState(null);
  const [draft, setDraft] = React.useState({});
  const [errors, setErrors] = React.useState({});
  const [busy, setBusy] = React.useState(false);
  const [saved, setSaved] = React.useState(null);
  const [msg, setMsg] = React.useState(null);
  const load = React.useCallback(async () => {
    const d = await apiGet(`/api/cousins/${c.slug}/settings`);
    if (d) setData(d);
  }, [c.slug]);
  React.useEffect(() => {
    setData(null); setDraft({}); setErrors({}); setSaved(null); setMsg(null);
    if (!c.remote) load();
  }, [c.slug, load]);
  if (c.remote || !data) return null;
  const f = data.fields || {};
  const valueOf = (n) => (n in draft ? draft[n] : (f[n] || {}).value);
  const set = (n, v) => { setDraft(d => Object.assign({}, d, { [n]: v })); setSaved(null); setMsg(null); };
  const changes = cousinSettingChanges(f, draft);
  const dirty = Object.keys(changes).length > 0;
  const flipDraft = valueOf("lifecycle.flip_at") ?? "";
  const flipBad = flipAtProblem(flipDraft);

  const save = async () => {
    if (!dirty || busy || flipBad) return;
    setBusy(true); setErrors({}); setMsg(null);
    try {
      const { r, d } = await apiSend("POST", `/api/cousins/${c.slug}/settings`, { changes });
      if (r.status === 400 && d.errors) { setErrors(d.errors); return; }
      if (d.written) {
        // cousin.toml took the value, the harness settings did not: say both
        setDraft({}); load();
        setErrors({ changes: d.error });
        return;
      }
      if (!r.ok || !d.ok) throw new Error(d.error || `HTTP ${r.status}`);
      setDraft({});
      if (d.settings) setData(Object.assign({ slug: c.slug }, d.settings));
      setSaved(d.changed.length ? { restart: d.restart_required, note: d.note } : null);
      if (!d.changed.length) setMsg("nothing changed");
    } catch (e) {
      setErrors({ changes: String(e.message || e) });
    } finally {
      setBusy(false);
    }
  };

  const attribution = f["agent.commit_attribution"] || {};
  const install = attribution.install || {};
  const field = (n) => {
    const row = f[n];
    const v = valueOf(n);
    if (n === "agent.commit_attribution") {
      const sel = v === true ? "on" : v === false ? "off" : "";
      return (
        <select className="sel" value={sel} disabled={busy}
                onChange={e => set(n, e.target.value === "" ? null : e.target.value === "on")}>
          <option value="">install default ({install.value === false ? "off" : install.value === true ? "on" : "unreadable"})</option>
          <option value="on">on: the harness adds its attribution</option>
          <option value="off">off: no Co-Authored-By, no "Generated with"</option>
        </select>
      );
    }
    if (row.type === "bool") {
      return (
        <label style={{ display: "inline-flex", gap: 6, alignItems: "center" }}>
          <input type="checkbox" checked={!!v} disabled={busy} onChange={e => set(n, e.target.checked)} />
          <span style={agentMono}>{v ? "true" : "false"}</span>
        </label>
      );
    }
    if (row.type === "choice") {
      return (
        <select className="sel" value={v ?? ""} disabled={busy}
                onChange={e => set(n, e.target.value === "" ? null : e.target.value)}>
          <option value="">install default ({row.install || "off"})</option>
          {(row.choices || []).map(ch => <option key={ch} value={ch}>{ch}</option>)}
        </select>
      );
    }
    if (row.type === "count") {
      return <input className="txt" type="number" min="0" step="1" value={v ?? ""} disabled={busy} style={{ width: 90 }}
                    onChange={e => set(n, e.target.value === "" ? null : Number(e.target.value))} />;
    }
    if (row.type === "repos") {
      // a list in the server's order; null (the reset) shows the default
      const reset = n in draft ? draft[n] === null : !row.set;
      const chosen = Array.isArray(v) ? v : (row.default || []);
      return (
        <div style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
          {(row.choices || []).map(r => (
            <label key={r} style={{ display: "inline-flex", gap: 4, alignItems: "center" }}>
              <input type="checkbox" checked={chosen.includes(r)} disabled={busy}
                     onChange={e => set(n, cousinRepoToggle(row.choices, chosen, r, e.target.checked))} />
              <span style={agentMono}>{r}</span>
            </label>
          ))}
          {reset ? <span style={agentHint}>default</span>
                 : <button className="btn ghost" style={agentSmall} disabled={busy} onClick={() => set(n, null)}>use the default</button>}
        </div>
      );
    }
    return <input className="txt" value={v ?? ""} disabled={busy} style={{ width: "100%", fontFamily: "var(--mono)" }}
                  placeholder={n === "lifecycle.flip_at" ? `install default (${row.install || "never"})`
                               : n === "memory.review_model" ? "the cousin's own model" : ""}
                  onChange={e => set(n, e.target.value === "" && n !== "cousin.name" ? null : e.target.value)} />;
  };
  const ro = data.readonly || {};
  const roText = (v) => Array.isArray(v) ? (v.length ? v.map(h => typeof h === "string" ? h : (h.name || h.cmd || JSON.stringify(h))).join("; ") : "none")
                                         : (v == null || v === "" ? "-" : String(v));
  return (
    <>
      <SectionLabel style={{ marginTop: 20 }}>cousin settings</SectionLabel>
      <div data-cousin-settings style={{ display: "flex", flexDirection: "column", gap: 8 }}>
        <dl className="kv" style={{ gridTemplateColumns: "110px 1fr" }}>
          {Object.keys(f).map(n => (
            <React.Fragment key={n}>
              <dt title={`cousin.toml [${n.split(".")[0]}] ${n.split(".")[1]}`}>{COUSIN_SETTING_LABELS[n] || n}</dt>
              <dd style={{ display: "flex", flexDirection: "column", gap: 3 }}>
                {field(n)}
                {n === "lifecycle.flip_at" && (
                  <span style={agentHint}>effective: {f[n].effective || "never"}{flipBad ? ` · ${flipBad}` : ""}</span>
                )}
                {n === "agent.commit_attribution" && (
                  <span style={agentHint}>
                    effective: {attribution.effective == null ? "unknown" : attribution.effective ? "on" : "off"} · install default {install.value == null ? "unknown" : String(install.value)} from {install.source}
                  </span>
                )}
                <span style={agentHint}>{f[n].hint}{f[n].restart ? "" : " · applies without a restart"}</span>
                {(errors[n] || (data.errors || {})[n]) && <span style={agentErr}>{errors[n] || data.errors[n]}</span>}
              </dd>
            </React.Fragment>
          ))}
          {Object.keys(ro).map(n => (
            <React.Fragment key={n}>
              <dt title={(data.readonly_why || {})[n]}>{n.replace(".", " ").replace(/_/g, " ")}</dt>
              <dd style={{ color: "var(--fg-2)" }} title={(data.readonly_why || {})[n]}>{roText(ro[n])} <span style={agentHint}>read-only</span></dd>
            </React.Fragment>
          ))}
        </dl>
        <div style={{ display: "flex", gap: 6, alignItems: "center", flexWrap: "wrap" }}>
          <button className="btn primary" style={agentSmall} disabled={!dirty || busy || !!flipBad} onClick={save}>
            {busy ? "saving..." : "save"}
          </button>
          {dirty && <button className="btn ghost" style={agentSmall} disabled={busy}
                            onClick={() => { setDraft({}); setErrors({}); }}>discard</button>}
          {msg && <span style={agentHint}>{msg}</span>}
        </div>
        {errors.changes && <span style={agentErr}>{errors.changes}</span>}
        {saved && saved.note && <span style={agentHint}>{saved.note}</span>}
        {saved && (saved.restart
          ? <AgentRestartOffer cousin={c} />
          : <span style={agentHint}><Pill tone="green">saved</Pill> applies without a restart</span>)}
      </div>
    </>
  );
}

registerSlot("inspector.lane", { id: "agent", order: 10,
                                 render: ({ cousin }) => <AgentSettingsPanel cousin={cousin} /> });
// its own entry: the cousin settings do not wait on, or fail with, GET .../agent
registerSlot("inspector.lane", { id: "cousin-settings", order: 11,
                                 render: ({ cousin }) => <CousinSettingsPanel cousin={cousin} /> });

Object.assign(window, {
  AgentSettingsPanel, CousinSettingsPanel, AgentRestartOffer, AgentField, agentLaneReads,
  agentChanges, cousinSettingChanges, cousinRepoToggle, agentOpSettled, agentOpPolled, openKindSwitch,
});
