// decisions.jsx: the Decisions view (registerView "decisions"), this
// package's own file (index.html's package block). Its routes are
// cousin_lib/console/routes_decisions.py; the concept is docs/decisions.md.
//
// A cousin asks the operator a question with its `decision` tool; this view
// lists the open ones across every cousin, grouped by cousin and then by
// group (a skill's stop point is a group too), each with its question, why,
// its options as buttons (the recommended one marked) and a free-text box.
// An answer goes to POST /api/decisions/<id>/answer. The answered ones are
// below, collapsed, with who answered and when, and what each still owes
// ("memory not written", "turn not delivered"): the console's event poller
// retries those, and "retry now" posts /api/decisions/redeliver. The view refetches on the
// decisions-refresh event (re-dispatched by app.jsx as
// "fw-decisions-refresh") and on a 15 s fallback poll.
//
// An approval (kind "approval": an sdk runner holds a tool call that a
// policy.toml `ask` names) shows as an ApprovalCard: the tool, its target,
// the rule, the input, the time left, and its three fixed options; the
// pattern box is what "approve and remember" keeps. Below the lists, the
// standing approvals (GET /api/approvals, each with a revoke button) and
// the newest audit lines.

// ---- decision helpers (pure: no React, no fetch; tests run them in node) ----

// The title a group of decisions shows: a skill's stop point, else the
// group's name, else nothing (a decision on its own).
function decisionGroupTitle(d) {
  if (!d) return "";
  if (d.skill) return "skill " + d.skill + ", stop " + (d.stop || "-");
  return d.grp ? "group " + d.grp : "";
}

// The open decisions as [{cousin, groups: [{key, title, rows}]}]: cousins
// in the order their oldest open question was asked, and within a cousin
// its groups the same way; a decision with no group is a group of one.
function decisionGroups(rows) {
  const cousins = [];
  const byCousin = {};
  for (const d of (rows || []).filter(r => r.status === "open").sort((a, b) => a.id - b.id)) {
    let c = byCousin[d.cousin];
    if (!c) { c = byCousin[d.cousin] = { cousin: d.cousin, groups: [], byKey: {} }; cousins.push(c); }
    const key = d.grp ? "g:" + d.grp : "d:" + d.id;
    let g = c.byKey[key];
    if (!g) { g = c.byKey[key] = { key, title: decisionGroupTitle(d), rows: [] }; c.groups.push(g); }
    g.rows.push(d);
  }
  return cousins.map(c => ({ cousin: c.cousin, groups: c.groups }));
}

// An answer as it is said back: "a: option text", a free-text note after
// it when there is one, or the free text alone.
function decisionAnswerText(d) {
  if (!d) return "";
  const opt = (d.options || []).find(o => o.key === d.answer_option);
  const free = (d.answer || "").trim();
  if (opt) return opt.key + ": " + opt.text + (free && free !== opt.text ? " (" + free + ")" : "");
  return free;
}

// The seconds an open approval has left before its runner denies the call;
// null when it has no deadline.
function approvalSecondsLeft(d, nowMs) {
  const at = d && d.context && d.context.deadline ? Date.parse(d.context.deadline) : NaN;
  if (isNaN(at)) return null;
  return Math.max(0, Math.round((at - (nowMs === undefined ? Date.now() : nowMs)) / 1000));
}

// An audit line in words: "answer #12 once by ana", "standing_used #3".
function approvalAuditText(e) {
  if (!e) return "";
  const id = e.id !== undefined ? " #" + e.id : (e.standing !== undefined ? " standing #" + e.standing : "");
  const parts = [e.event + id];
  if (e.tool) parts.push(e.tool);
  if (e.option) parts.push(e.option);
  if (e.by) parts.push("by " + e.by);
  if (e.why) parts.push("(" + e.why + ")");
  if (e.note) parts.push("note: " + e.note);
  return parts.join(" ");
}

// What an answered decision still owes, in words; "" when nothing. One
// that can never reach its cousin says so with the reason: only "retry
// now" tries it again.
function decisionOwes(d) {
  if (!d || d.status !== "answered") return "";
  if (d.undeliverable) return "undeliverable: " + d.undeliverable;
  const out = [];
  if (!d.remembered) out.push("memory not written");
  if (!d.delivered) out.push("turn not delivered");
  return out.join(", ");
}
// ---- end decision helpers ----

function ApprovalCard({ d, busy, onAnswer, answerable }) {
  const ctx = d.context || {};
  const [text, setText] = React.useState("");
  // empty: "approve and remember" keeps exactly this call (all its input);
  // a pattern is the operator's explicit widening to "this target, any input"
  const [pattern, setPattern] = React.useState("");
  const [now, setNow] = React.useState(Date.now());
  React.useEffect(() => { const id = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(id); }, []);
  const left = approvalSecondsLeft(d, now);
  const send = (option) => onAnswer(d, option, text.trim(), option === "remember" ? pattern.trim() : "");
  const locked = busy || !answerable;
  return (
    <div className="panel" data-decision={d.id} data-approval={d.id}
         style={{ marginBottom: 8, padding: "10px 14px", borderLeft: "3px solid var(--amber)" }}>
      <div style={{ display: "flex", gap: 8, alignItems: "baseline", flexWrap: "wrap" }}>
        <span style={{ fontFamily: "var(--mono)", fontSize: 11, color: "var(--fg-3)" }}>#{d.id} approval</span>
        <span style={{ fontWeight: 600 }}>@{d.cousin} wants to call {ctx.tool}</span>
        <span style={{ flex: 1 }} />
        {left !== null && <span className="mono" style={{ fontSize: 11, color: left < 60 ? "var(--red)" : "var(--fg-2)" }}>
          {left > 0 ? `denied in ${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}` : "timing out"}</span>}
      </div>
      <div className="muted" style={{ marginTop: 4, fontSize: 12 }}>
        rule: {ctx.rule || "-"}{ctx.agent_id ? " (from a subagent)" : ""}
      </div>
      <div style={{ marginTop: 6, fontSize: 12 }}>
        <span className="muted">{ctx.target_kind || "target"}: </span>
        <code style={{ whiteSpace: "pre-wrap", wordBreak: "break-all" }}>{ctx.target}</code>
      </div>
      <details style={{ marginTop: 6 }}>
        <summary className="muted" style={{ fontSize: 11, cursor: "pointer" }}>
          the whole input{ctx.truncated ? ` (cut: ${ctx.input_chars} characters, shown in part)` : ""}</summary>
        <pre className="mono" style={{ fontSize: 11, whiteSpace: "pre-wrap", wordBreak: "break-all", maxHeight: 260, overflow: "auto" }}>{ctx.input}</pre>
      </details>
      {ctx.truncated && <div style={{ marginTop: 4, fontSize: 11, color: "var(--amber)" }}>
        This call is longer than the console keeps: you see part of it.</div>}
      {!answerable && <div data-approval-locked style={{ marginTop: 6, fontSize: 12, color: "var(--amber)" }}>
        Only a logged-in console user can answer an approval, and this console has no users:
        add one with <code>cousin-console adduser</code>. Unanswered, the call is denied at its deadline.</div>}
      <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 8 }}>
        {(d.options || []).map(o => (
          <button key={o.key} className={"btn" + (o.key === "deny" ? " danger" : o.key === "once" ? " primary" : "")}
                  disabled={locked} data-option={o.key}
                  onClick={() => send(o.key)} title={o.key === "remember"
                    ? (pattern.trim() ? "approve, and let calls whose target matches the pattern run without asking, whatever their other input (* and ? never match ; & | ` $ < > \\ or a line break, and in a path never /: ** does)"
                                      : "approve, and let exactly this call run again without asking (a Bash description or timeout may differ; any other field may not)")
                    : o.text}>
            {o.text}
          </button>
        ))}
      </div>
      <div style={{ display: "flex", gap: 6, marginTop: 8, alignItems: "flex-start" }}>
        <span className="muted" style={{ fontSize: 11, paddingTop: 4 }}>remember pattern</span>
        <textarea className="txt mono" rows={pattern.includes("\n") ? 4 : 1} style={{ flex: 1 }}
                  value={pattern} data-approval-pattern disabled={locked}
                  onChange={e => setPattern(e.target.value)}
                  placeholder={"empty: remember exactly this call. A glob widens it to this " + (ctx.target_kind || "target") + " with any other input: * any run of characters and ? one, never ; & | ` $ < > \\ or a line break"
                               + (ctx.target_kind === "path" ? "; in a path * stays in one directory, ** crosses, .. never matches" : "")} />
        {ctx.pattern && <button className="btn ghost" disabled={locked} data-approval-widen
                                onClick={() => setPattern(ctx.pattern)}
                                title="fill the box with this target, to edit it into a wider glob">use the target</button>}
      </div>
      <div style={{ display: "flex", gap: 6, marginTop: 6 }}>
        <input className="txt" style={{ flex: 1 }} value={text} onChange={e => setText(e.target.value)}
               disabled={locked}
               placeholder="a note: why (the cousin reads it on a deny; a standing approval keeps it)" />
      </div>
    </div>
  );
}

function ApprovalsPanel({ busy, setBusy, setStatus }) {
  const [data, setData] = React.useState(null);
  const [showAll, setShowAll] = React.useState(false);
  const pull = React.useCallback(async () => {
    const d = await apiGet("/api/approvals?limit=50");
    if (d) setData(d);
  }, []);
  React.useEffect(() => {
    pull();
    const on = () => pull();
    window.addEventListener("fw-decisions-refresh", on);
    const id = setInterval(() => { if (!document.hidden) pull(); }, 15000);
    return () => { window.removeEventListener("fw-decisions-refresh", on); clearInterval(id); };
  }, [pull]);
  const revoke = async (s) => {
    setBusy(true);
    try {
      const { r, d } = await apiSend("POST", `/api/approvals/standing/${s.id}/revoke`, {});
      if (!r.ok || d.error) throw new Error(d.error || `HTTP ${r.status}`);
      setStatus({ ok: true, msg: `revoked standing approval #${s.id}` });
      await pull();
    } catch (e) {
      setStatus({ ok: false, msg: String(e.message || e) });
    } finally { setBusy(false); }
  };
  if (!data) return null;
  const standing = (data.standing || []).filter(s => showAll || s.status === "active");
  const audit = data.audit || [];
  return (
    <div style={{ marginTop: 24 }} data-approvals-panel>
      <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 6 }}>
        <span className="eyebrow">standing approvals</span>
        <span style={{ flex: 1 }} />
        <button className="btn ghost" onClick={() => setShowAll(!showAll)}>
          {showAll ? "active only" : "show expired and revoked"}</button>
      </div>
      {standing.length === 0 ? <div className="muted">No standing approval{showAll ? "" : " is active"}.</div> : (
        <table className="data" data-approvals-standing>
          <thead><tr><th>id</th><th>cousin</th><th>rule</th><th>tool</th><th>matches</th><th>added by</th><th>reason</th><th>created</th><th>expires</th><th>uses</th><th></th></tr></thead>
          <tbody>
            {standing.map(s => (
              <tr key={s.id} data-standing={s.id}>
                <td className="mono">#{s.id}</td>
                <td>@{s.cousin}</td>
                <td className="mono">{s.rule}</td>
                <td className="mono">{s.tool}</td>
                <td className="mono" style={{ wordBreak: "break-all", whiteSpace: "pre-wrap" }}>
                  {s.match === "exact" ? "exactly the approved call: " + (s.target || "") : s.pattern}</td>
                <td>{s.added_by}</td>
                <td>{s.reason}</td>
                <td className="mono">{(s.created_at || "").replace("T", " ").slice(0, 16)}</td>
                <td className="mono">{(s.expires_at || "").replace("T", " ").slice(0, 16)}</td>
                <td className="mono">{s.uses}</td>
                <td>{s.status === "active"
                  ? <button className="btn" disabled={busy} data-revoke={s.id} onClick={() => revoke(s)}>revoke</button>
                  : <span className="muted">{s.status}</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <div className="eyebrow" style={{ marginTop: 16, marginBottom: 6 }}>approvals audit (newest first)</div>
      {audit.length === 0 ? <div className="muted">Nothing yet.</div> : (
        <table className="data" data-approvals-audit>
          <thead><tr><th>when</th><th>cousin</th><th>what</th></tr></thead>
          <tbody>
            {audit.map((e, i) => (
              <tr key={i}>
                <td className="mono">{(e.at || "").replace("T", " ").slice(0, 19)}</td>
                <td>@{e.cousin}</td>
                <td className="mono" style={{ wordBreak: "break-all" }}>{approvalAuditText(e)}{e.target ? ": " + e.target : ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}

function DecisionCard({ d, busy, onAnswer }) {
  const [text, setText] = React.useState("");
  const send = (option) => onAnswer(d, option, text.trim());
  return (
    <div className="panel" data-decision={d.id} style={{ marginBottom: 8, padding: "10px 14px" }}>
      <div style={{ display: "flex", gap: 8, alignItems: "baseline" }}>
        <span style={{ fontFamily: "var(--mono)", fontSize: 11, color: "var(--fg-3)" }}>#{d.id}</span>
        <span style={{ fontWeight: 600 }}>{d.question}</span>
      </div>
      {d.why && <div className="muted" style={{ marginTop: 4, fontSize: 12 }}>{d.why}</div>}
      {(d.options || []).length > 0 && (
        <div style={{ display: "flex", gap: 6, flexWrap: "wrap", marginTop: 8 }}>
          {d.options.map(o => {
            const recommended = o.key === d.recommendation;
            return (
              <button key={o.key} className={"btn" + (recommended ? " primary" : "")} disabled={busy}
                      data-option={o.key} onClick={() => send(o.key)}
                      title={recommended ? "recommended by @" + d.cousin : "answer " + o.key}>
                {o.key}: {o.text}{recommended ? " (recommended)" : ""}
              </button>
            );
          })}
        </div>
      )}
      {d.recommendation && !(d.options || []).some(o => o.key === d.recommendation) && (
        <div className="muted" style={{ marginTop: 6, fontSize: 12 }}>recommended: {d.recommendation}</div>
      )}
      <div style={{ display: "flex", gap: 6, marginTop: 8 }}>
        <input className="txt" style={{ flex: 1 }} value={text} onChange={e => setText(e.target.value)}
               placeholder={(d.options || []).length ? "a note with the option, or an answer of your own" : "your answer"} />
        <button className="btn" disabled={busy || !text.trim()} onClick={() => send("")}
                title="answer with this text only">answer</button>
      </div>
    </div>
  );
}

function DecisionsView() {
  const [rows, setRows] = React.useState(null);
  const [open, setOpen] = React.useState(0);
  const [answerable, setAnswerable] = React.useState(false);
  const [busy, setBusy] = React.useState(false);
  const [status, setStatus] = React.useState(null);
  const [showAnswered, setShowAnswered] = React.useState(false);

  const pull = React.useCallback(async () => {
    const d = await apiGet("/api/decisions");
    if (d) { setRows(d.decisions || []); setOpen(d.open || 0); setAnswerable(!!d.approvals_answerable); }
  }, []);

  React.useEffect(() => {
    pull();
    const on = () => pull();
    window.addEventListener("fw-decisions-refresh", on);
    const id = setInterval(() => { if (!document.hidden) pull(); }, 15000);
    return () => { window.removeEventListener("fw-decisions-refresh", on); clearInterval(id); };
  }, [pull]);

  const answer = async (d, option, text, pattern) => {
    setBusy(true);
    try {
      const body = {};
      if (option) body.option = option;
      if (text) body.answer = text;
      if (pattern) body.pattern = pattern;
      const { r, d: out } = await apiSend("POST", `/api/decisions/${d.id}/answer`, body);
      if (!r.ok || out.error) throw new Error(out.error || `HTTP ${r.status}`);
      const how = { delivered: "sent to @" + d.cousin, waiting: "kept until its group is answered",
                    pending: "kept; delivery is retried",
                    undeliverable: "kept, but it cannot reach @" + d.cousin,
                    runner: "@" + d.cousin + "'s runner reads it" }[out.decision.delivery] || "";
      setStatus({ ok: true, msg: `answered #${d.id}` + (how ? ", " + how : "") });
      await pull();
    } catch (e) {
      setStatus({ ok: false, msg: String(e.message || e) });
    } finally { setBusy(false); }
  };

  const retry = async () => {
    setBusy(true);
    try {
      const { r, d: out } = await apiSend("POST", "/api/decisions/redeliver", {});
      if (!r.ok || out.error) throw new Error(out.error || `HTTP ${r.status}`);
      const sent = (out.tried || []).filter(t => t.ok).length;
      setStatus({ ok: true, msg: `retried: ${sent} of ${(out.tried || []).length} turns sent` });
      await pull();
    } catch (e) {
      setStatus({ ok: false, msg: String(e.message || e) });
    } finally { setBusy(false); }
  };

  if (rows === null) return <div className="wrap-pad muted">loading decisions...</div>;
  const grouped = decisionGroups(rows);
  const answered = rows.filter(r => r.status === "answered");
  const owing = answered.filter(d => decisionOwes(d)).length;
  return (
    <div className="wrap-pad" data-decisions-view>
      <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 12 }}>
        <span className="eyebrow" data-decisions-open>{open} open {open === 1 ? "decision" : "decisions"}</span>
        <span style={{ flex: 1 }} />
        {owing > 0 && <button className="btn" disabled={busy} onClick={retry} data-decisions-retry
                              title="retry the memories and turns answers still owe">retry now ({owing} owed)</button>}
        {status && <span style={{ fontSize: 11, fontFamily: "var(--mono)", color: status.ok ? "var(--green)" : "var(--red)" }}>{status.msg}</span>}
      </div>
      {grouped.length === 0 && <div className="muted">No cousin is waiting on a decision.</div>}
      {grouped.map(c => (
        <div key={c.cousin} style={{ marginBottom: 16 }}>
          <div className="eyebrow" style={{ marginBottom: 6 }}>@{c.cousin}</div>
          {c.groups.map(g => (
            <div key={g.key} data-decision-group={g.key} style={{ marginLeft: g.title ? 8 : 0 }}>
              {g.title && <div style={{ fontFamily: "var(--mono)", fontSize: 11, color: "var(--fg-2)", margin: "4px 0" }}>
                {g.title}{g.rows.length > 1 ? " (answers go back together)" : ""}</div>}
              {g.rows.map(d => d.kind === "approval"
                ? <ApprovalCard key={d.id} d={d} busy={busy} onAnswer={answer} answerable={answerable} />
                : <DecisionCard key={d.id} d={d} busy={busy} onAnswer={answer} />)}
            </div>
          ))}
        </div>
      ))}
      <ApprovalsPanel busy={busy} setBusy={setBusy} setStatus={setStatus} />
      {answered.length > 0 && (
        <div style={{ marginTop: 20 }}>
          <button className="btn ghost" onClick={() => setShowAnswered(!showAnswered)}>
            {showAnswered ? "hide" : "show"} {answered.length} answered
          </button>
          {showAnswered && (
            <table className="data" style={{ marginTop: 8 }} data-decisions-answered>
              <thead><tr><th>id</th><th>cousin</th><th>question</th><th>answer</th><th>by</th><th>when</th><th>owed</th></tr></thead>
              <tbody>
                {answered.map(d => (
                  <tr key={d.id}>
                    <td className="mono">#{d.id}</td>
                    <td>@{d.cousin}</td>
                    <td>{d.question}{decisionGroupTitle(d) ? <div className="muted" style={{ fontSize: 11 }}>{decisionGroupTitle(d)}</div> : null}</td>
                    <td>{decisionAnswerText(d)}</td>
                    <td>{d.answered_by}</td>
                    <td className="mono">{(d.answered_at || "").replace("T", " ").slice(0, 16)}</td>
                    <td className={decisionOwes(d) ? "" : "muted"}>{decisionOwes(d) || "nothing"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      )}
    </div>
  );
}

Object.assign(window, { DecisionsView, decisionGroups, decisionGroupTitle, decisionAnswerText,
                        decisionOwes, approvalSecondsLeft, approvalAuditText });

registerView({ id: "decisions", label: "Decisions", icon: I.list, order: 40,
               render: (props) => <DecisionsView {...props} /> });
