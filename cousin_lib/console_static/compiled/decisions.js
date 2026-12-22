function decisionGroupTitle(d) {
  if (!d) return "";
  if (d.skill) return "skill " + d.skill + ", stop " + (d.stop || "-");
  return d.grp ? "group " + d.grp : "";
}
function decisionGroups(rows) {
  const cousins = [];
  const byCousin = {};
  for (const d of (rows || []).filter((r) => r.status === "open").sort((a, b) => a.id - b.id)) {
    let c = byCousin[d.cousin];
    if (!c) {
      c = byCousin[d.cousin] = { cousin: d.cousin, groups: [], byKey: {} };
      cousins.push(c);
    }
    const key = d.grp ? "g:" + d.grp : "d:" + d.id;
    let g = c.byKey[key];
    if (!g) {
      g = c.byKey[key] = { key, title: decisionGroupTitle(d), rows: [] };
      c.groups.push(g);
    }
    g.rows.push(d);
  }
  return cousins.map((c) => ({ cousin: c.cousin, groups: c.groups }));
}
function decisionAnswerText(d) {
  if (!d) return "";
  const opt = (d.options || []).find((o) => o.key === d.answer_option);
  const free = (d.answer || "").trim();
  if (opt) return opt.key + ": " + opt.text + (free && free !== opt.text ? " (" + free + ")" : "");
  return free;
}
function decisionsInChat(cousin, chatUser, sessionUser) {
  if (!cousin || cousin.remote) return false;
  const key = (name) => String(name || "").normalize("NFC").toLowerCase().replace(/ /g, "_");
  return key(cousin.operator || sessionUser) === key(chatUser);
}
function decisionHasChat(cousins, slug) {
  const c = (cousins || []).find((x) => x.slug === slug);
  return !!c && c.type !== "worker" && !c.remote;
}
function decisionsShown(rows) {
  return (rows || []).filter((r) => r.status === "open").map((r) => r.id).sort((a, b) => a - b).join(",");
}
function decisionsNewest(rows) {
  return (rows || []).reduce((n, d) => Math.max(n, d.id), 0);
}
function approvalSecondsLeft(d, nowMs) {
  const at = d && d.context && d.context.deadline ? Date.parse(d.context.deadline) : NaN;
  if (isNaN(at)) return null;
  return Math.max(0, Math.round((at - (nowMs === void 0 ? Date.now() : nowMs)) / 1e3));
}
function approvalAuditText(e) {
  if (!e) return "";
  const id = e.id !== void 0 ? " #" + e.id : e.standing !== void 0 ? " standing #" + e.standing : "";
  const parts = [e.event + id];
  if (e.tool) parts.push(e.tool);
  if (e.option) parts.push(e.option);
  if (e.by) parts.push("by " + e.by);
  if (e.why) parts.push("(" + e.why + ")");
  if (e.note) parts.push("note: " + e.note);
  return parts.join(" ");
}
function decisionOwes(d) {
  if (!d || d.status !== "answered") return "";
  if (d.undeliverable) return "undeliverable: " + d.undeliverable;
  const out = [];
  if (!d.remembered) out.push("memory not written");
  if (!d.delivered) out.push("turn not delivered");
  return out.join(", ");
}
function ApprovalCard({ d, busy, onAnswer, answerable }) {
  const ctx = d.context || {};
  const [text, setText] = React.useState("");
  const [pattern, setPattern] = React.useState("");
  const [now, setNow] = React.useState(Date.now());
  React.useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 1e3);
    return () => clearInterval(id);
  }, []);
  const left = approvalSecondsLeft(d, now);
  const send = (option) => onAnswer(d, option, text.trim(), option === "remember" ? pattern.trim() : "");
  const locked = busy || !answerable;
  return /* @__PURE__ */ React.createElement(
    "div",
    {
      className: "panel",
      "data-decision": d.id,
      "data-approval": d.id,
      style: { marginBottom: 8, padding: "10px 14px", borderLeft: "3px solid var(--amber)" }
    },
    /* @__PURE__ */ React.createElement("div", { style: { display: "flex", gap: 8, alignItems: "baseline", flexWrap: "wrap" } }, /* @__PURE__ */ React.createElement("span", { style: { fontFamily: "var(--mono)", fontSize: 11, color: "var(--fg-3)" } }, "#", d.id, " approval"), /* @__PURE__ */ React.createElement("span", { style: { fontWeight: 600 } }, "@", d.cousin, " wants to call ", ctx.tool), /* @__PURE__ */ React.createElement("span", { style: { flex: 1 } }), left !== null && /* @__PURE__ */ React.createElement("span", { className: "mono", style: { fontSize: 11, color: left < 60 ? "var(--red)" : "var(--fg-2)" } }, left > 0 ? `denied in ${Math.floor(left / 60)}:${String(left % 60).padStart(2, "0")}` : "timing out")),
    /* @__PURE__ */ React.createElement("div", { className: "muted", style: { marginTop: 4, fontSize: 12 } }, "rule: ", ctx.rule || "-", ctx.agent_id ? " (from a subagent)" : ""),
    /* @__PURE__ */ React.createElement("div", { style: { marginTop: 6, fontSize: 12 } }, /* @__PURE__ */ React.createElement("span", { className: "muted" }, ctx.target_kind || "target", ": "), /* @__PURE__ */ React.createElement("code", { style: { whiteSpace: "pre-wrap", wordBreak: "break-all" } }, ctx.target)),
    /* @__PURE__ */ React.createElement("details", { style: { marginTop: 6 } }, /* @__PURE__ */ React.createElement("summary", { className: "muted", style: { fontSize: 11, cursor: "pointer" } }, "the whole input", ctx.truncated ? ` (cut: ${ctx.input_chars} characters, shown in part)` : ""), /* @__PURE__ */ React.createElement("pre", { className: "mono", style: { fontSize: 11, whiteSpace: "pre-wrap", wordBreak: "break-all", maxHeight: 260, overflow: "auto" } }, ctx.input)),
    ctx.truncated && /* @__PURE__ */ React.createElement("div", { style: { marginTop: 4, fontSize: 11, color: "var(--amber)" } }, "This call is longer than the console keeps: you see part of it."),
    !answerable && /* @__PURE__ */ React.createElement("div", { "data-approval-locked": true, style: { marginTop: 6, fontSize: 12, color: "var(--amber)" } }, "Only a logged-in console user can answer an approval, and this console has no users: add one with ", /* @__PURE__ */ React.createElement("code", null, "cousin-console adduser"), ". Unanswered, the call is denied at its deadline."),
    /* @__PURE__ */ React.createElement("div", { style: { display: "flex", gap: 6, flexWrap: "wrap", marginTop: 8 } }, (d.options || []).map((o) => /* @__PURE__ */ React.createElement(
      "button",
      {
        key: o.key,
        className: "btn" + (o.key === "deny" ? " danger" : o.key === "once" ? " primary" : ""),
        disabled: locked,
        "data-option": o.key,
        onClick: () => send(o.key),
        title: o.key === "remember" ? pattern.trim() ? "approve, and let calls whose target matches the pattern run without asking, whatever their other input (* and ? never match ; & | ` $ < > \\ or a line break, and in a path never /: ** does)" : "approve, and let exactly this call run again without asking (a Bash description or timeout may differ; any other field may not)" : o.text
      },
      o.text
    ))),
    /* @__PURE__ */ React.createElement("div", { style: { display: "flex", gap: 6, marginTop: 8, alignItems: "flex-start" } }, /* @__PURE__ */ React.createElement("span", { className: "muted", style: { fontSize: 11, paddingTop: 4 } }, "remember pattern"), /* @__PURE__ */ React.createElement(
      "textarea",
      {
        className: "txt mono",
        rows: pattern.includes("\n") ? 4 : 1,
        style: { flex: 1 },
        value: pattern,
        "data-approval-pattern": true,
        disabled: !answerable,
        onChange: (e) => setPattern(e.target.value),
        placeholder: "empty: remember exactly this call. A glob widens it to this " + (ctx.target_kind || "target") + " with any other input: * any run of characters and ? one, never ; & | ` $ < > \\ or a line break" + (ctx.target_kind === "path" ? "; in a path * stays in one directory, ** crosses, .. never matches" : "")
      }
    ), ctx.pattern && /* @__PURE__ */ React.createElement(
      "button",
      {
        className: "btn ghost",
        disabled: locked,
        "data-approval-widen": true,
        onClick: () => setPattern(ctx.pattern),
        title: "fill the box with this target, to edit it into a wider glob"
      },
      "use the target"
    )),
    /* @__PURE__ */ React.createElement("div", { style: { display: "flex", gap: 6, marginTop: 6 } }, /* @__PURE__ */ React.createElement(
      "input",
      {
        className: "txt",
        style: { flex: 1 },
        value: text,
        onChange: (e) => setText(e.target.value),
        disabled: !answerable,
        placeholder: "a note: why (the cousin reads it on a deny; a standing approval keeps it)"
      }
    ))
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
    const id = setInterval(() => {
      if (!document.hidden) pull();
    }, 15e3);
    return () => {
      window.removeEventListener("fw-decisions-refresh", on);
      clearInterval(id);
    };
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
    } finally {
      setBusy(false);
    }
  };
  if (!data) return null;
  const standing = (data.standing || []).filter((s) => showAll || s.status === "active");
  const audit = data.audit || [];
  return /* @__PURE__ */ React.createElement("div", { style: { marginTop: 24 }, "data-approvals-panel": true }, /* @__PURE__ */ React.createElement("div", { style: { display: "flex", alignItems: "center", gap: 10, marginBottom: 6 } }, /* @__PURE__ */ React.createElement("span", { className: "eyebrow" }, "standing approvals"), /* @__PURE__ */ React.createElement("span", { style: { flex: 1 } }), /* @__PURE__ */ React.createElement("button", { className: "btn ghost", onClick: () => setShowAll(!showAll) }, showAll ? "active only" : "show expired and revoked")), standing.length === 0 ? /* @__PURE__ */ React.createElement("div", { className: "muted" }, "No standing approval", showAll ? "" : " is active", ".") : /* @__PURE__ */ React.createElement("table", { className: "data", "data-approvals-standing": true }, /* @__PURE__ */ React.createElement("thead", null, /* @__PURE__ */ React.createElement("tr", null, /* @__PURE__ */ React.createElement("th", null, "id"), /* @__PURE__ */ React.createElement("th", null, "cousin"), /* @__PURE__ */ React.createElement("th", null, "rule"), /* @__PURE__ */ React.createElement("th", null, "tool"), /* @__PURE__ */ React.createElement("th", null, "matches"), /* @__PURE__ */ React.createElement("th", null, "added by"), /* @__PURE__ */ React.createElement("th", null, "reason"), /* @__PURE__ */ React.createElement("th", null, "created"), /* @__PURE__ */ React.createElement("th", null, "expires"), /* @__PURE__ */ React.createElement("th", null, "uses"), /* @__PURE__ */ React.createElement("th", null))), /* @__PURE__ */ React.createElement("tbody", null, standing.map((s) => /* @__PURE__ */ React.createElement("tr", { key: s.id, "data-standing": s.id }, /* @__PURE__ */ React.createElement("td", { className: "mono" }, "#", s.id), /* @__PURE__ */ React.createElement("td", null, "@", s.cousin), /* @__PURE__ */ React.createElement("td", { className: "mono" }, s.rule), /* @__PURE__ */ React.createElement("td", { className: "mono" }, s.tool), /* @__PURE__ */ React.createElement("td", { className: "mono", style: { wordBreak: "break-all", whiteSpace: "pre-wrap" } }, s.match === "exact" ? "exactly the approved call: " + (s.target || "") : s.pattern), /* @__PURE__ */ React.createElement("td", null, s.added_by), /* @__PURE__ */ React.createElement("td", null, s.reason), /* @__PURE__ */ React.createElement("td", { className: "mono" }, (s.created_at || "").replace("T", " ").slice(0, 16)), /* @__PURE__ */ React.createElement("td", { className: "mono" }, (s.expires_at || "").replace("T", " ").slice(0, 16)), /* @__PURE__ */ React.createElement("td", { className: "mono" }, s.uses), /* @__PURE__ */ React.createElement("td", null, s.status === "active" ? /* @__PURE__ */ React.createElement("button", { className: "btn", disabled: busy, "data-revoke": s.id, onClick: () => revoke(s) }, "revoke") : /* @__PURE__ */ React.createElement("span", { className: "muted" }, s.status)))))), /* @__PURE__ */ React.createElement("div", { className: "eyebrow", style: { marginTop: 16, marginBottom: 6 } }, "approvals audit (newest first)"), audit.length === 0 ? /* @__PURE__ */ React.createElement("div", { className: "muted" }, "Nothing yet.") : /* @__PURE__ */ React.createElement("table", { className: "data", "data-approvals-audit": true }, /* @__PURE__ */ React.createElement("thead", null, /* @__PURE__ */ React.createElement("tr", null, /* @__PURE__ */ React.createElement("th", null, "when"), /* @__PURE__ */ React.createElement("th", null, "cousin"), /* @__PURE__ */ React.createElement("th", null, "what"))), /* @__PURE__ */ React.createElement("tbody", null, audit.map((e, i) => /* @__PURE__ */ React.createElement("tr", { key: i }, /* @__PURE__ */ React.createElement("td", { className: "mono" }, (e.at || "").replace("T", " ").slice(0, 19)), /* @__PURE__ */ React.createElement("td", null, "@", e.cousin), /* @__PURE__ */ React.createElement("td", { className: "mono", style: { wordBreak: "break-all" } }, approvalAuditText(e), e.target ? ": " + e.target : ""))))));
}
function DecisionCard({ d, busy, onAnswer }) {
  const [text, setText] = React.useState("");
  const send = (option) => onAnswer(d, option, text.trim());
  return /* @__PURE__ */ React.createElement("div", { className: "panel", "data-decision": d.id, style: { marginBottom: 8, padding: "10px 14px" } }, /* @__PURE__ */ React.createElement("div", { style: { display: "flex", gap: 8, alignItems: "baseline" } }, /* @__PURE__ */ React.createElement("span", { style: { fontFamily: "var(--mono)", fontSize: 11, color: "var(--fg-3)" } }, "#", d.id), /* @__PURE__ */ React.createElement("span", { className: "dec-question" }, d.question)), d.why && /* @__PURE__ */ React.createElement("div", { className: "muted dec-why" }, d.why), (d.options || []).length > 0 && /* @__PURE__ */ React.createElement("div", { className: "dec-options" }, d.options.map((o) => {
    const recommended = o.key === d.recommendation;
    return /* @__PURE__ */ React.createElement(
      "button",
      {
        key: o.key,
        className: "btn" + (recommended ? " primary" : ""),
        disabled: busy,
        "data-option": o.key,
        onClick: () => send(o.key),
        title: recommended ? "recommended by @" + d.cousin : "answer " + o.key
      },
      o.key,
      ": ",
      o.text,
      recommended ? " (recommended)" : ""
    );
  })), d.recommendation && !(d.options || []).some((o) => o.key === d.recommendation) && /* @__PURE__ */ React.createElement("div", { className: "muted", style: { marginTop: 6, fontSize: 12 } }, "recommended: ", d.recommendation), /* @__PURE__ */ React.createElement("div", { style: { display: "flex", gap: 6, marginTop: 8 } }, /* @__PURE__ */ React.createElement(
    "input",
    {
      className: "txt",
      style: { flex: 1 },
      value: text,
      onChange: (e) => setText(e.target.value),
      placeholder: (d.options || []).length ? "a note with the option, or an answer of your own" : "your answer"
    }
  ), /* @__PURE__ */ React.createElement(
    "button",
    {
      className: "btn",
      disabled: busy || !text.trim(),
      onClick: () => send(""),
      title: "answer with this text only"
    },
    "answer"
  )));
}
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
      const how = {
        delivered: "sent to @" + d.cousin,
        waiting: "kept until its group is answered",
        pending: "kept; delivery is retried",
        undeliverable: "kept, but it cannot reach @" + d.cousin,
        runner: "@" + d.cousin + "'s runner reads it"
      }[out.decision.delivery] || "";
      setStatus({ ok: true, msg: `answered #${d.id}` + (how ? ", " + how : "") });
    } catch (e) {
      setStatus({ ok: false, msg: String(e.message || e) });
    }
    try {
      await pull();
    } finally {
      setBusy(false);
    }
  };
  return { busy, setBusy, status, setStatus, answer };
}
const CARDS_STILL_MS = 1e3;
function useCardsMoved(rows) {
  const shown = decisionsShown(rows);
  const [still, setStill] = React.useState(shown);
  React.useEffect(() => {
    if (still === shown) return;
    setStill(null);
    const id = setTimeout(() => setStill(shown), CARDS_STILL_MS);
    return () => clearTimeout(id);
  }, [shown]);
  return still !== shown;
}
function useDecisionsRefresh(pull) {
  React.useEffect(() => {
    pull();
    const on = () => pull();
    window.addEventListener("fw-decisions-refresh", on);
    const id = setInterval(() => {
      if (!document.hidden) pull();
    }, 15e3);
    return () => {
      window.removeEventListener("fw-decisions-refresh", on);
      clearInterval(id);
    };
  }, [pull]);
}
function DecisionGroups({ groups, busy, onAnswer, answerable }) {
  return groups.map((g) => /* @__PURE__ */ React.createElement("div", { key: g.key, "data-decision-group": g.key }, g.title && /* @__PURE__ */ React.createElement("div", { className: "dec-group" }, g.title, g.rows.length > 1 ? " (answers go back together)" : ""), g.rows.map((d) => d.kind === "approval" ? /* @__PURE__ */ React.createElement(ApprovalCard, { key: d.id, d, busy, onAnswer, answerable }) : /* @__PURE__ */ React.createElement(DecisionCard, { key: d.id, d, busy, onAnswer }))));
}
function PinnedDecisions({ cousin }) {
  const slug = cousin.slug;
  const foldKey = "fw_decisions_folded:" + slug;
  const [rows, setRows] = React.useState([]);
  const [answerable, setAnswerable] = React.useState(false);
  const [folded, setFolded] = React.useState(() => {
    try {
      return Number(localStorage.getItem(foldKey)) || 0;
    } catch (_e) {
      return 0;
    }
  });
  const asked = React.useRef(0);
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
  React.useEffect(() => {
    if (!status || !status.ok) return;
    const id = setTimeout(() => setStatus(null), 5e3);
    return () => clearTimeout(id);
  }, [status]);
  if (!rows.length && !status) return null;
  const newest = decisionsNewest(rows);
  const shut = rows.length > 0 && folded >= newest;
  const fold = (to) => {
    setFolded(to);
    try {
      localStorage.setItem(foldKey, String(to));
    } catch (_e) {
    }
  };
  return /* @__PURE__ */ React.createElement("div", { className: "chat-pinned", "data-pinned-decisions": rows.length }, /* @__PURE__ */ React.createElement("div", { className: "chat-pinned-bar" }, rows.length > 0 && /* @__PURE__ */ React.createElement(
    "button",
    {
      className: "btn ghost",
      "aria-expanded": !shut,
      onClick: () => fold(shut ? 0 : newest),
      title: shut ? "show them" : "close them while you read; a new question opens this again"
    },
    shut ? "▸" : "▾",
    " ",
    rows.length,
    " open ",
    rows.length === 1 ? "decision" : "decisions"
  ), status && /* @__PURE__ */ React.createElement("span", { className: "dec-status", style: { color: status.ok ? "var(--green)" : "var(--red)" } }, status.msg)), !shut && rows.length > 0 && /* @__PURE__ */ React.createElement("div", { className: "chat-pinned-list" }, decisionGroups(rows).map((c) => /* @__PURE__ */ React.createElement(DecisionGroups, { key: c.cousin, groups: c.groups, busy: busy || moved, onAnswer: answer, answerable }))));
}
function DecisionRow({ d }) {
  const title = decisionGroupTitle(d);
  const owes = decisionOwes(d);
  const said = d.status === "answered" ? decisionAnswerText(d) : d.status === "withdrawn" ? "withdrawn" + (d.closed_reason ? ": " + d.closed_reason : "") : "open";
  return /* @__PURE__ */ React.createElement("div", { className: "dec-row", "data-decision-row": d.id }, /* @__PURE__ */ React.createElement("div", { className: "dec-row-head" }, /* @__PURE__ */ React.createElement("span", null, "#", d.id, d.kind === "approval" ? " approval" : ""), /* @__PURE__ */ React.createElement("span", null, "@", d.cousin), /* @__PURE__ */ React.createElement("span", null, (d.answered_at || d.created_at || "").replace("T", " ").slice(0, 16)), d.answered_by && /* @__PURE__ */ React.createElement("span", null, "by ", d.answered_by), title && /* @__PURE__ */ React.createElement("span", null, title), owes && /* @__PURE__ */ React.createElement("span", { style: { color: "var(--amber)" } }, owes)), /* @__PURE__ */ React.createElement("div", { className: "dec-question" }, d.question), /* @__PURE__ */ React.createElement("div", { className: "dec-said" + (d.status === "answered" ? "" : " muted") }, said), (d.why || (d.options || []).length > 0) && /* @__PURE__ */ React.createElement("details", null, /* @__PURE__ */ React.createElement("summary", { className: "muted" }, "why, and the options"), d.why && /* @__PURE__ */ React.createElement("div", { className: "muted dec-why" }, d.why), (d.options || []).map((o) => /* @__PURE__ */ React.createElement("div", { key: o.key, className: "dec-opt" + (o.key === d.answer_option ? " picked" : "") }, o.key, ": ", o.text, o.key === d.recommendation ? " (recommended)" : ""))));
}
const DECISION_SHOWS = [
  { id: "answered", label: "answered", query: "status=answered" },
  { id: "withdrawn", label: "withdrawn", query: "status=withdrawn" },
  { id: "owed", label: "still owed", query: "status=answered&owed=1" },
  { id: "all", label: "all", query: "" }
];
const DECISIONS_PAGE = 50;
function DecisionsTab({ cousins, onOpen }) {
  const [text, setText] = React.useState("");
  const [query, setQuery] = React.useState("");
  const [who, setWho] = React.useState("");
  const [show, setShow] = React.useState("answered");
  const [limit, setLimit] = React.useState(DECISIONS_PAGE);
  const [found, setFound] = React.useState(null);
  const [open, setOpen] = React.useState([]);
  const [answerable, setAnswerable] = React.useState(false);
  React.useEffect(() => {
    const id = setTimeout(() => {
      setQuery(text.trim());
      setLimit(DECISIONS_PAGE);
    }, 250);
    return () => clearTimeout(id);
  }, [text]);
  const asked = React.useRef(0);
  const pull = React.useCallback(async () => {
    const mine = ++asked.current;
    const parts = [
      DECISION_SHOWS.find((x) => x.id === show).query,
      who && "cousin=" + encodeURIComponent(who),
      query && "q=" + encodeURIComponent(query),
      "limit=" + limit
    ].filter(Boolean);
    const [d, o] = await Promise.all([
      apiGet("/api/decisions?" + parts.join("&")),
      apiGet("/api/decisions?status=open")
    ]);
    if (mine !== asked.current) return;
    if (d) setFound(d);
    if (o) {
      setOpen(o.decisions || []);
      setAnswerable(!!o.approvals_answerable);
    }
  }, [show, who, query, limit]);
  useDecisionsRefresh(pull);
  const { busy, setBusy, status, setStatus, answer } = useDecisionAnswers(pull);
  const moved = useCardsMoved(open);
  const retry = async () => {
    setBusy(true);
    try {
      const { r, d: out } = await apiSend("POST", "/api/decisions/redeliver", {});
      if (!r.ok || out.error) throw new Error(out.error || `HTTP ${r.status}`);
      const sent = (out.tried || []).filter((t) => t.ok).length;
      setStatus({ ok: true, msg: `retried: ${sent} of ${(out.tried || []).length} turns sent` });
      await pull();
    } catch (e) {
      setStatus({ ok: false, msg: String(e.message || e) });
    } finally {
      setBusy(false);
    }
  };
  if (found === null) return /* @__PURE__ */ React.createElement("div", { className: "wrap-pad muted" }, "loading decisions...");
  const rows = found.decisions || [];
  const groups = decisionGroups(open);
  return /* @__PURE__ */ React.createElement("div", { className: "wrap-pad", "data-decisions-tab": true, style: { maxWidth: 1100 } }, groups.length > 0 && /* @__PURE__ */ React.createElement("div", { className: "dec-open", "data-decisions-open": open.length }, /* @__PURE__ */ React.createElement("span", { className: "eyebrow" }, "open, answered in the chat"), groups.filter((c) => decisionHasChat(cousins, c.cousin)).map((c) => {
    const n = c.groups.reduce((sum, g) => sum + g.rows.length, 0);
    return /* @__PURE__ */ React.createElement(
      "button",
      {
        key: c.cousin,
        className: "btn",
        "data-open-chat": c.cousin,
        onClick: () => onOpen && onOpen(c.cousin)
      },
      "@",
      c.cousin,
      ": ",
      n
    );
  })), groups.filter((c) => !decisionHasChat(cousins, c.cousin)).map((c) => /* @__PURE__ */ React.createElement("div", { key: c.cousin, style: { marginBottom: 16 } }, /* @__PURE__ */ React.createElement("div", { className: "eyebrow", style: { marginBottom: 6 } }, "@", c.cousin, ", no chat here"), /* @__PURE__ */ React.createElement(DecisionGroups, { groups: c.groups, busy: busy || moved, onAnswer: answer, answerable }))), /* @__PURE__ */ React.createElement("div", { className: "dec-filters" }, /* @__PURE__ */ React.createElement(
    "input",
    {
      className: "txt",
      type: "search",
      value: text,
      onChange: (e) => setText(e.target.value),
      placeholder: "search questions, answers, options, #id",
      "aria-label": "search the decisions"
    }
  ), /* @__PURE__ */ React.createElement(
    "select",
    {
      className: "sel",
      value: who,
      "aria-label": "cousin",
      onChange: (e) => {
        setWho(e.target.value);
        setLimit(DECISIONS_PAGE);
      }
    },
    /* @__PURE__ */ React.createElement("option", { value: "" }, "every cousin"),
    (cousins || []).filter((c) => !c.remote && (!c.hidden || c.slug === who || (window.__fwSettings || {}).showHidden)).map((c) => /* @__PURE__ */ React.createElement("option", { key: c.slug, value: c.slug }, "@", c.slug))
  ), /* @__PURE__ */ React.createElement(
    "select",
    {
      className: "sel",
      value: show,
      "aria-label": "status",
      onChange: (e) => {
        setShow(e.target.value);
        setLimit(DECISIONS_PAGE);
      }
    },
    DECISION_SHOWS.map((x) => /* @__PURE__ */ React.createElement("option", { key: x.id, value: x.id }, x.label))
  ), /* @__PURE__ */ React.createElement("span", { className: "muted", "data-decisions-total": true }, found.total, " found"), /* @__PURE__ */ React.createElement("span", { style: { flex: 1 } }), found.owed > 0 && /* @__PURE__ */ React.createElement(
    "button",
    {
      className: "btn",
      disabled: busy,
      onClick: retry,
      "data-decisions-retry": true,
      title: "retry the memories and turns answers still owe"
    },
    "retry now (",
    found.owed,
    " owed)"
  ), status && /* @__PURE__ */ React.createElement("span", { className: "dec-status", style: { color: status.ok ? "var(--green)" : "var(--red)" } }, status.msg)), rows.length === 0 && /* @__PURE__ */ React.createElement("div", { className: "muted" }, "Nothing matches."), rows.map((d) => /* @__PURE__ */ React.createElement(DecisionRow, { key: d.id, d })), found.total > rows.length && /* @__PURE__ */ React.createElement("button", { className: "btn ghost", "data-decisions-more": true, onClick: () => setLimit(limit + DECISIONS_PAGE) }, "show more (", found.total - rows.length, " left)"), /* @__PURE__ */ React.createElement(ApprovalsPanel, { busy, setBusy, setStatus }));
}
Object.assign(window, {
  PinnedDecisions,
  DecisionsTab,
  decisionGroups,
  decisionGroupTitle,
  decisionAnswerText,
  decisionOwes,
  decisionsInChat,
  decisionHasChat,
  decisionsNewest,
  decisionsShown,
  approvalSecondsLeft,
  approvalAuditText
});
registerSlot("chat.pinned", {
  id: "decisions",
  order: 10,
  render: ({ cousin, chatUser, sessionUser }) => decisionsInChat(cousin, chatUser, sessionUser) ? /* @__PURE__ */ React.createElement(PinnedDecisions, { cousin }) : null
});
registerSlot("system.tabs", {
  id: "decisions",
  label: "decisions",
  order: 32,
  render: ({ cousins, onOpen }) => /* @__PURE__ */ React.createElement(DecisionsTab, { cousins, onOpen })
});
