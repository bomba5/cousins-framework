// decisions.jsx: the questions cousins ask the operator, and the calls an
// sdk runner holds for a yes. This package's own file (index.html's package
// block). Its routes are cousin_lib/console/routes_decisions.py; the concept
// is docs/decisions.md.
//
//   PinnedDecisions (slot chat.pinned)   one cousin's open decisions, above
//     the message box of its chat, answered there: each with its question,
//     why, its options as buttons (the recommended one marked) and a
//     free-text box. A group (a skill's stop point is one too) is titled:
//     its answers go back together. The strip folds away and comes back with
//     a new question. Shown in the operator's own thread only.
//   DecisionsTab (slot system.tabs)   the history: a search over every
//     decision, newest first, with what an answer still owes ("memory not
//     written", "turn not delivered": the console's event poller retries
//     those, and "retry now" posts /api/decisions/redeliver). Open ones are
//     links to their chats; one whose cousin has no chat here is answered in
//     place. Below, the standing approvals (GET /api/approvals, each with a
//     revoke button) and the newest audit lines.
//
// Both refetch on the decisions-refresh event (re-dispatched by app.jsx as
// "fw-decisions-refresh") and on a 15 s fallback poll. An answer goes to
// POST /api/decisions/<id>/answer.
//
// An approval (kind "approval": an sdk runner holds a tool call that a
// policy.toml `ask` names) shows as an ApprovalCard: the tool, its target,
// the rule, the input, the time left, and its three fixed options; the
// pattern box is what "approve and remember" keeps.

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

// Whether a chat thread is where this cousin's open decisions belong: its
// operator's own thread (their answers go back on it), or that of whoever is
// logged in when it has no operator. Another person's chat with the cousin
// never shows them. Names compare as the chat store keys them
// (storage.normalize_chat_user).
function decisionsInChat(cousin, chatUser, sessionUser) {
  if (!cousin || cousin.remote) return false;
  const key = (name) => String(name || "").normalize("NFC").toLowerCase().replace(/ /g, "_");
  return key(cousin.operator || sessionUser) === key(chatUser);
}

// Whether a cousin has a chat to answer in: a worker has none, and one that
// was removed is not in the fleet.
function decisionHasChat(cousins, slug) {
  const c = (cousins || []).find(x => x.slug === slug);
  return !!c && c.type !== "worker" && !c.remote;
}

// The cards on screen, as one string: when it changes, cards have moved
// (useCardsMoved).
function decisionsShown(rows) {
  return (rows || []).filter(r => r.status === "open").map(r => r.id).sort((a, b) => a - b).join(",");
}

// The newest id among open decisions: folding the strip hides these, and a
// later question opens it again.
function decisionsNewest(rows) {
  return (rows || []).reduce((n, d) => Math.max(n, d.id), 0);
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
                  value={pattern} data-approval-pattern disabled={!answerable}
                  onChange={e => setPattern(e.target.value)}
                  placeholder={"empty: remember exactly this call. A glob widens it to this " + (ctx.target_kind || "target") + " with any other input: * any run of characters and ? one, never ; & | ` $ < > \\ or a line break"
                               + (ctx.target_kind === "path" ? "; in a path * stays in one directory, ** crosses, .. never matches" : "")} />
        {ctx.pattern && <button className="btn ghost" disabled={locked} data-approval-widen
                                onClick={() => setPattern(ctx.pattern)}
                                title="fill the box with this target, to edit it into a wider glob">use the target</button>}
      </div>
      <div style={{ display: "flex", gap: 6, marginTop: 6 }}>
        <input className="txt" style={{ flex: 1 }} value={text} onChange={e => setText(e.target.value)}
               disabled={!answerable}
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
        <span className="dec-question">{d.question}</span>
      </div>
      {d.why && <div className="muted dec-why">{d.why}</div>}
      {(d.options || []).length > 0 && (
        <div className="dec-options">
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

// Sending answers, for the strip and the tab: {busy, status, answer(d, option,
// text, pattern)}. `pull` refetches the list after each one, a refused one
// too (it may have been answered or withdrawn meanwhile).
function useDecisionAnswers(pull) {
  const [busy, setBusy] = React.useState(false);
  const [status, setStatus] = React.useState(null);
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
    } catch (e) {
      setStatus({ ok: false, msg: String(e.message || e) });
    }
    try { await pull(); } finally { setBusy(false); }
  };
  return { busy, setBusy, status, setStatus, answer };
}

// True from the render in which the open cards change until they have stood
// still for CARDS_STILL_MS. A question that comes or goes, by whoever's hand,
// moves the others, and an answer cannot be taken back: a click aimed at one
// card must not land on the card that took its place. Their buttons are
// disabled meanwhile, never the text boxes: somebody may be typing.
const CARDS_STILL_MS = 1000;
function useCardsMoved(rows) {
  const shown = decisionsShown(rows);
  const [still, setStill] = React.useState(shown);
  React.useEffect(() => {
    if (still === shown) return;
    setStill(null);                    // back to the old cards within the second is a move too
    const id = setTimeout(() => setStill(shown), CARDS_STILL_MS);
    return () => clearTimeout(id);
  }, [shown]);
  return still !== shown;
}

// Runs `pull` now, on every decisions-refresh event, and every 15 s.
function useDecisionsRefresh(pull) {
  React.useEffect(() => {
    pull();
    const on = () => pull();
    window.addEventListener("fw-decisions-refresh", on);
    const id = setInterval(() => { if (!document.hidden) pull(); }, 15000);
    return () => { window.removeEventListener("fw-decisions-refresh", on); clearInterval(id); };
  }, [pull]);
}

// One cousin's open decisions, group by group.
function DecisionGroups({ groups, busy, onAnswer, answerable }) {
  return groups.map(g => (
    <div key={g.key} data-decision-group={g.key}>
      {g.title && <div className="dec-group">
        {g.title}{g.rows.length > 1 ? " (answers go back together)" : ""}</div>}
      {g.rows.map(d => d.kind === "approval"
        ? <ApprovalCard key={d.id} d={d} busy={busy} onAnswer={onAnswer} answerable={answerable} />
        : <DecisionCard key={d.id} d={d} busy={busy} onAnswer={onAnswer} />)}
    </div>
  ));
}

// The strip over the message box. Mounted per cousin (Slot keys it by slug),
// so one chat's cards never show in another's.
function PinnedDecisions({ cousin }) {
  const slug = cousin.slug;
  const foldKey = "fw_decisions_folded:" + slug;
  const [rows, setRows] = React.useState([]);
  const [answerable, setAnswerable] = React.useState(false);
  const [folded, setFolded] = React.useState(() => {
    try { return Number(localStorage.getItem(foldKey)) || 0; } catch (_e) { return 0; }
  });
  const asked = React.useRef(0);                     // a slow answer never replaces a later one
  const pull = React.useCallback(async () => {
    const mine = ++asked.current;
    const d = await apiGet(`/api/decisions?status=open&cousin=${encodeURIComponent(slug)}`);
    if (!d || mine !== asked.current) return;
    setRows(d.decisions || []);
    setAnswerable(!!d.approvals_answerable);
  }, [slug]);
  useDecisionsRefresh(pull);
  const moved = useCardsMoved(rows);
  const { busy, status, setStatus, answer } = useDecisionAnswers(pull);
  // "answered #4, sent to @wren" goes by itself; a refusal stays
  React.useEffect(() => {
    if (!status || !status.ok) return;
    const id = setTimeout(() => setStatus(null), 5000);
    return () => clearTimeout(id);
  }, [status]);
  if (!rows.length && !status) return null;
  const newest = decisionsNewest(rows);
  const shut = rows.length > 0 && folded >= newest;
  const fold = (to) => {
    setFolded(to);
    try { localStorage.setItem(foldKey, String(to)); } catch (_e) { /* storage unavailable */ }
  };
  return (
    <div className="chat-pinned" data-pinned-decisions={rows.length}>
      <div className="chat-pinned-bar">
        {rows.length > 0 && (
          <button className="btn ghost" aria-expanded={!shut} onClick={() => fold(shut ? 0 : newest)}
                  title={shut ? "show them" : "close them while you read; a new question opens this again"}>
            {shut ? "\u25b8" : "\u25be"} {rows.length} open {rows.length === 1 ? "decision" : "decisions"}</button>
        )}
        {status && <span className="dec-status" style={{ color: status.ok ? "var(--green)" : "var(--red)" }}>{status.msg}</span>}
      </div>
      {!shut && rows.length > 0 && (
        <div className="chat-pinned-list">
          {decisionGroups(rows).map(c => (
            <DecisionGroups key={c.cousin} groups={c.groups} busy={busy || moved} onAnswer={answer} answerable={answerable} />
          ))}
        </div>
      )}
    </div>
  );
}

// One settled (or open) decision in the history; its reasons and options
// open under it.
function DecisionRow({ d }) {
  const title = decisionGroupTitle(d);
  const owes = decisionOwes(d);
  const said = d.status === "answered" ? decisionAnswerText(d)
    : d.status === "withdrawn" ? "withdrawn" + (d.closed_reason ? ": " + d.closed_reason : "") : "open";
  return (
    <div className="dec-row" data-decision-row={d.id}>
      <div className="dec-row-head">
        <span>#{d.id}{d.kind === "approval" ? " approval" : ""}</span>
        <span>@{d.cousin}</span>
        <span>{(d.answered_at || d.created_at || "").replace("T", " ").slice(0, 16)}</span>
        {d.answered_by && <span>by {d.answered_by}</span>}
        {title && <span>{title}</span>}
        {owes && <span style={{ color: "var(--amber)" }}>{owes}</span>}
      </div>
      <div className="dec-question">{d.question}</div>
      <div className={"dec-said" + (d.status === "answered" ? "" : " muted")}>{said}</div>
      {(d.why || (d.options || []).length > 0) && (
        <details>
          <summary className="muted">why, and the options</summary>
          {d.why && <div className="muted dec-why">{d.why}</div>}
          {(d.options || []).map(o => (
            <div key={o.key} className={"dec-opt" + (o.key === d.answer_option ? " picked" : "")}>
              {o.key}: {o.text}{o.key === d.recommendation ? " (recommended)" : ""}</div>
          ))}
        </details>
      )}
    </div>
  );
}

// What the history's status box asks the route for.
const DECISION_SHOWS = [
  { id: "answered", label: "answered", query: "status=answered" },
  { id: "withdrawn", label: "withdrawn", query: "status=withdrawn" },
  { id: "owed", label: "still owed", query: "status=answered&owed=1" },
  { id: "all", label: "all", query: "" },
];
const DECISIONS_PAGE = 50;

function DecisionsTab({ cousins, onOpen }) {
  const [text, setText] = React.useState("");
  const [query, setQuery] = React.useState("");      // the text, once typing pauses
  const [who, setWho] = React.useState("");
  const [show, setShow] = React.useState("answered");
  const [limit, setLimit] = React.useState(DECISIONS_PAGE);
  const [found, setFound] = React.useState(null);    // the route's answer for the filters
  const [open, setOpen] = React.useState([]);
  const [answerable, setAnswerable] = React.useState(false);

  React.useEffect(() => {
    const id = setTimeout(() => { setQuery(text.trim()); setLimit(DECISIONS_PAGE); }, 250);
    return () => clearTimeout(id);
  }, [text]);
  const asked = React.useRef(0);                     // a slow answer never replaces a later one
  const pull = React.useCallback(async () => {
    const mine = ++asked.current;
    const parts = [DECISION_SHOWS.find(x => x.id === show).query, who && "cousin=" + encodeURIComponent(who),
                   query && "q=" + encodeURIComponent(query), "limit=" + limit].filter(Boolean);
    const [d, o] = await Promise.all([apiGet("/api/decisions?" + parts.join("&")),
                                      apiGet("/api/decisions?status=open")]);
    if (mine !== asked.current) return;
    if (d) setFound(d);
    if (o) { setOpen(o.decisions || []); setAnswerable(!!o.approvals_answerable); }
  }, [show, who, query, limit]);
  useDecisionsRefresh(pull);
  const { busy, setBusy, status, setStatus, answer } = useDecisionAnswers(pull);
  const moved = useCardsMoved(open);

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

  if (found === null) return <div className="wrap-pad muted">loading decisions...</div>;
  const rows = found.decisions || [];
  const groups = decisionGroups(open);
  return (
    <div className="wrap-pad" data-decisions-tab style={{ maxWidth: 1100 }}>
      {groups.length > 0 && (
        <div className="dec-open" data-decisions-open={open.length}>
          <span className="eyebrow">open, answered in the chat</span>
          {groups.filter(c => decisionHasChat(cousins, c.cousin)).map(c => {
            const n = c.groups.reduce((sum, g) => sum + g.rows.length, 0);
            return <button key={c.cousin} className="btn" data-open-chat={c.cousin}
                           onClick={() => onOpen && onOpen(c.cousin)}>@{c.cousin}: {n}</button>;
          })}
        </div>
      )}
      {groups.filter(c => !decisionHasChat(cousins, c.cousin)).map(c => (
        <div key={c.cousin} style={{ marginBottom: 16 }}>
          <div className="eyebrow" style={{ marginBottom: 6 }}>@{c.cousin}, no chat here</div>
          <DecisionGroups groups={c.groups} busy={busy || moved} onAnswer={answer} answerable={answerable} />
        </div>
      ))}
      <div className="dec-filters">
        <input className="txt" type="search" value={text} onChange={e => setText(e.target.value)}
               placeholder="search questions, answers, options, #id" aria-label="search the decisions" />
        <select className="sel" value={who} aria-label="cousin"
                onChange={e => { setWho(e.target.value); setLimit(DECISIONS_PAGE); }}>
          <option value="">every cousin</option>
          {(cousins || []).filter(c => !c.remote && (!c.hidden || c.slug === who || (window.__fwSettings || {}).showHidden))
            .map(c => <option key={c.slug} value={c.slug}>@{c.slug}</option>)}
        </select>
        <select className="sel" value={show} aria-label="status"
                onChange={e => { setShow(e.target.value); setLimit(DECISIONS_PAGE); }}>
          {DECISION_SHOWS.map(x => <option key={x.id} value={x.id}>{x.label}</option>)}
        </select>
        <span className="muted" data-decisions-total>{found.total} found</span>
        <span style={{ flex: 1 }} />
        {found.owed > 0 && <button className="btn" disabled={busy} onClick={retry} data-decisions-retry
                                   title="retry the memories and turns answers still owe">retry now ({found.owed} owed)</button>}
        {status && <span className="dec-status" style={{ color: status.ok ? "var(--green)" : "var(--red)" }}>{status.msg}</span>}
      </div>
      {rows.length === 0 && <div className="muted">Nothing matches.</div>}
      {rows.map(d => <DecisionRow key={d.id} d={d} />)}
      {found.total > rows.length && (
        <button className="btn ghost" data-decisions-more onClick={() => setLimit(limit + DECISIONS_PAGE)}>
          show more ({found.total - rows.length} left)</button>
      )}
      <ApprovalsPanel busy={busy} setBusy={setBusy} setStatus={setStatus} />
    </div>
  );
}

Object.assign(window, { PinnedDecisions, DecisionsTab, decisionGroups, decisionGroupTitle, decisionAnswerText,
                        decisionOwes, decisionsInChat, decisionHasChat, decisionsNewest, decisionsShown,
                        approvalSecondsLeft, approvalAuditText });

registerSlot("chat.pinned", { id: "decisions", order: 10,
  render: ({ cousin, chatUser, sessionUser }) => decisionsInChat(cousin, chatUser, sessionUser)
    ? <PinnedDecisions cousin={cousin} /> : null });
registerSlot("system.tabs", { id: "decisions", label: "decisions", order: 32,
  render: ({ cousins, onOpen }) => <DecisionsTab cousins={cousins} onOpen={onOpen} /> });
