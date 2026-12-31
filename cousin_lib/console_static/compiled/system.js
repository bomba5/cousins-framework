function SysNote({ msg }) {
  if (!msg) return null;
  return /* @__PURE__ */ React.createElement("div", { style: { margin: "6px 0" } }, /* @__PURE__ */ React.createElement("span", { className: `pill ${msg.ok ? "green" : "red"}` }, msg.ok ? "ok" : "refused"), /* @__PURE__ */ React.createElement("span", { className: "mono", style: { marginLeft: 8, fontSize: 11, color: "var(--fg-2)" } }, msg.text));
}
function SysConfirmButton({
  label,
  confirmLabel = "click again to confirm",
  onConfirm,
  tone = "danger",
  disabled = false,
  small = true
}) {
  const [armed, setArmed] = React.useState(false);
  React.useEffect(() => {
    if (!armed) return;
    const t = setTimeout(() => setArmed(false), 4e3);
    return () => clearTimeout(t);
  }, [armed]);
  const style = small ? { fontSize: 10, padding: "2px 8px", minHeight: 18 } : void 0;
  return /* @__PURE__ */ React.createElement(
    "button",
    {
      className: `btn ${tone}`,
      style,
      disabled,
      onClick: () => {
        if (!armed) {
          setArmed(true);
          return;
        }
        setArmed(false);
        onConfirm();
      }
    },
    armed ? confirmLabel : label
  );
}
async function sysSend(method, path, body) {
  try {
    const { r, d } = await apiSend(method, path, body);
    return { ok: r.ok && d && d.ok !== false, d: d || {}, status: r.status };
  } catch (e) {
    return { ok: false, d: { error: String(e.message || e) }, status: 0 };
  }
}
function SysRestartOffer({ restart, applies }) {
  const [msg, setMsg] = React.useState(null);
  if (!restart) {
    return applies ? /* @__PURE__ */ React.createElement("div", { className: "field" }, /* @__PURE__ */ React.createElement("span", { className: "hint" }, applies)) : null;
  }
  const go = async () => {
    const res = await sysSend("POST", restart.route || "/api/admin/restart/framework");
    if (!res.ok) {
      setMsg({ ok: false, text: res.d.error || `HTTP ${res.status}` });
      return;
    }
    setMsg({ ok: true, text: res.d.supervised === false ? "the console is not supervised: this restart is a stop; start it again by hand" : "console restart kicked off" });
    window.dispatchEvent(new CustomEvent("fw-restart", { detail: { target: "console", etaSeconds: res.d.eta_seconds || 4 } }));
  };
  return /* @__PURE__ */ React.createElement("div", { className: "field" }, /* @__PURE__ */ React.createElement("span", { className: "hint" }, applies, ". Needs a restart of: ", (restart.services || []).join(", "), ".", restart.note ? " " + restart.note + "." : ""), (restart.services || []).includes("console") && /* @__PURE__ */ React.createElement("div", null, /* @__PURE__ */ React.createElement(SysConfirmButton, { label: "restart console", onConfirm: go })), /* @__PURE__ */ React.createElement(SysNote, { msg }));
}
function SysPanel({ title, sub, right, children }) {
  return /* @__PURE__ */ React.createElement("div", { className: "panel", style: { marginTop: 14 } }, /* @__PURE__ */ React.createElement("div", { className: "panel-hdr" }, /* @__PURE__ */ React.createElement("span", { className: "title" }, title), sub && /* @__PURE__ */ React.createElement("span", { className: "mono", style: { color: "var(--fg-3)", fontSize: 11, marginLeft: 8 } }, sub), /* @__PURE__ */ React.createElement("span", { style: { flex: 1 } }), right), /* @__PURE__ */ React.createElement("div", { className: "panel-body", style: { padding: 14, display: "flex", flexDirection: "column", gap: 10 } }, children));
}
function SysSupervisorPanel() {
  const [st, setSt] = React.useState(null);
  const [failed, setFailed] = React.useState(false);
  const [msg, setMsg] = React.useState(null);
  const [busy, setBusy] = React.useState(null);
  const load = React.useCallback(async () => {
    const d = await apiGet("/api/system/supervisor");
    if (d) {
      setSt(d);
      setFailed(false);
    } else setFailed(true);
  }, []);
  React.useEffect(() => {
    load();
    const id = setInterval(load, 5e3);
    return () => clearInterval(id);
  }, [load]);
  const act = async (op, child, extra) => {
    setBusy(child + op);
    const path = op === "start" ? "/api/system/supervisor/start" : "/api/system/supervisor/stop";
    const res = await sysSend("POST", path, { child, ...extra || {} });
    setBusy(null);
    setMsg(res.ok ? { ok: true, text: `${child}: ${res.d.state || op}` } : { ok: false, text: res.d.error || `HTTP ${res.status}` });
    load();
  };
  const reload = async () => {
    const res = await sysSend("POST", "/api/system/supervisor/reload");
    setMsg(res.ok ? { ok: true, text: `rescanned: added ${(res.d.added || []).join(", ") || "-"}; removed ${(res.d.removed || []).join(", ") || "-"}` } : { ok: false, text: res.d.error || `HTTP ${res.status}` });
    load();
  };
  const restartConsole = async () => {
    const res = await sysSend("POST", "/api/admin/restart/framework");
    setMsg(res.ok ? { ok: true, text: "console restart kicked off" } : { ok: false, text: res.d.error || "refused" });
    if (res.ok) window.dispatchEvent(new CustomEvent("fw-restart", { detail: { target: "console", etaSeconds: res.d.eta_seconds || 4 } }));
  };
  const small = { fontSize: 10, padding: "2px 8px", minHeight: 18 };
  return /* @__PURE__ */ React.createElement(
    SysPanel,
    {
      title: "supervisor",
      sub: st && st.running ? `pid ${st.pid} · up since ${st.started || "-"}` : "",
      right: st && st.running && /* @__PURE__ */ React.createElement("button", { className: "btn", style: small, onClick: reload }, "reload")
    },
    /* @__PURE__ */ React.createElement(SysNote, { msg }),
    failed && /* @__PURE__ */ React.createElement(SysNote, { msg: { ok: false, text: "the console did not answer /api/system/supervisor" + (st ? "; showing the last answer" : "") } }),
    !st ? !failed && /* @__PURE__ */ React.createElement("span", { className: "muted" }, "loading...") : !st.running ? /* @__PURE__ */ React.createElement("div", { className: "field" }, /* @__PURE__ */ React.createElement("span", { className: "hint" }, st.running === false ? "no cousin-supervisor runs for this install" : "the supervisor did not answer", ": ", st.reason)) : /* @__PURE__ */ React.createElement("div", { className: "table-scroll" }, /* @__PURE__ */ React.createElement("table", { className: "data sys-children" }, /* @__PURE__ */ React.createElement("thead", null, /* @__PURE__ */ React.createElement("tr", null, /* @__PURE__ */ React.createElement("th", null, "child"), /* @__PURE__ */ React.createElement("th", null, "state"), /* @__PURE__ */ React.createElement("th", { className: "num" }, "pid"), /* @__PURE__ */ React.createElement("th", { className: "num" }, "restarts"), /* @__PURE__ */ React.createElement("th", null, "since"), /* @__PURE__ */ React.createElement("th", null, "reason"), /* @__PURE__ */ React.createElement("th", null))), /* @__PURE__ */ React.createElement("tbody", null, st.children.map((row) => {
      const a = row.actions || {};
      return /* @__PURE__ */ React.createElement("tr", { key: row.name }, /* @__PURE__ */ React.createElement("td", { className: "mono" }, row.name), /* @__PURE__ */ React.createElement("td", null, /* @__PURE__ */ React.createElement(StatePill, { state: row.state === "failing" ? "failed" : row.state === "backoff" ? "degraded" : row.state })), /* @__PURE__ */ React.createElement("td", { className: "num" }, row.pid || "-"), /* @__PURE__ */ React.createElement("td", { className: "num" }, row.restarts), /* @__PURE__ */ React.createElement("td", { className: "muted mono" }, row.since || "-"), /* @__PURE__ */ React.createElement("td", { className: "muted" }, row.reason || (row.last_exit != null ? `last exit ${row.last_exit}` : "")), /* @__PURE__ */ React.createElement("td", { style: { whiteSpace: "nowrap" } }, a.start && row.state !== "running" && /* @__PURE__ */ React.createElement("button", { className: "btn", style: small, disabled: busy === row.name + "start", onClick: () => act("start", row.name) }, "start"), a.stop && row.state !== "stopped" && /* @__PURE__ */ React.createElement(
        SysConfirmButton,
        {
          label: "stop",
          confirmLabel: a.confirm === "loops" ? "stops every loop: confirm" : "click again to stop",
          disabled: busy === row.name + "stop",
          onConfirm: () => act("stop", row.name, a.confirm ? { confirm: a.confirm } : null)
        }
      ), a.restart && /* @__PURE__ */ React.createElement(SysConfirmButton, { label: "restart", onConfirm: restartConsole }), !a.start && !a.stop && !a.restart && /* @__PURE__ */ React.createElement("span", { className: "muted", title: a.why }, "follows its runner")));
    })))),
    /* @__PURE__ */ React.createElement("span", { className: "hint mono", style: { fontSize: 11, color: "var(--fg-3)" } }, "the console restarts through its own route and is never stopped from here; a bridge follows its runner cousin")
  );
}
function SchedulesPanel({ slug, cousins }) {
  const fixed = !!slug;
  const [rows, setRows] = React.useState([]);
  const [history, setHistory] = React.useState(false);
  const [target, setTarget] = React.useState(slug || "");
  const [when, setWhen] = React.useState("in 30m");
  const [prompt, setPrompt] = React.useState("");
  const [msg, setMsg] = React.useState(null);
  const local = (cousins || []).filter((c) => !c.remote && c.type !== "remote");
  const load = React.useCallback(async () => {
    const base = fixed ? `/api/cousins/${slug}/schedules` : "/api/system/schedules";
    const d = await apiGet(history ? base + "?all=1" : base);
    if (d) setRows(d.schedules || []);
  }, [slug, fixed, history]);
  React.useEffect(() => {
    load();
  }, [load]);
  React.useEffect(() => {
    if (!target && local.length) setTarget(local[0].slug);
  }, [local.length]);
  const add = async () => {
    const res = await sysSend("POST", `/api/cousins/${target}/schedules`, { when, prompt });
    if (res.ok) {
      setPrompt("");
      setMsg({ ok: true, text: `#${res.d.schedule.id} for ${target} at ${res.d.schedule.when}` });
    } else setMsg({ ok: false, text: res.d.error || `HTTP ${res.status}` });
    load();
  };
  const cancel = async (row) => {
    const res = await sysSend("POST", `/api/cousins/${row.cousin}/schedules/${row.id}/cancel`);
    setMsg(res.ok ? { ok: true, text: `#${row.id} cancelled` } : { ok: false, text: res.d.error || "refused" });
    load();
  };
  const small = { fontSize: 10, padding: "2px 8px", minHeight: 18 };
  return /* @__PURE__ */ React.createElement(
    SysPanel,
    {
      title: "schedules",
      sub: "one-shot prompts (cousin-schedule)",
      right: /* @__PURE__ */ React.createElement("label", { className: "mono", style: { fontSize: 11 } }, /* @__PURE__ */ React.createElement("input", { type: "checkbox", checked: history, onChange: (e) => setHistory(e.target.checked) }), " history")
    },
    /* @__PURE__ */ React.createElement(SysNote, { msg }),
    rows.length === 0 ? /* @__PURE__ */ React.createElement("span", { className: "muted", style: { fontSize: 12 } }, "nothing ", history ? "scheduled" : "pending") : /* @__PURE__ */ React.createElement("div", { className: "table-scroll" }, /* @__PURE__ */ React.createElement("table", { className: "data sys-schedules" }, /* @__PURE__ */ React.createElement("thead", null, /* @__PURE__ */ React.createElement("tr", null, /* @__PURE__ */ React.createElement("th", { className: "num" }, "#"), !fixed && /* @__PURE__ */ React.createElement("th", null, "cousin"), /* @__PURE__ */ React.createElement("th", null, "when"), /* @__PURE__ */ React.createElement("th", null, "status"), /* @__PURE__ */ React.createElement("th", null, "prompt"), /* @__PURE__ */ React.createElement("th", null))), /* @__PURE__ */ React.createElement("tbody", null, rows.map((row) => /* @__PURE__ */ React.createElement("tr", { key: row.id }, /* @__PURE__ */ React.createElement("td", { className: "num" }, row.id), !fixed && /* @__PURE__ */ React.createElement("td", { className: "mono" }, row.cousin), /* @__PURE__ */ React.createElement("td", { className: "mono" }, row.when), /* @__PURE__ */ React.createElement("td", null, /* @__PURE__ */ React.createElement(Pill, { tone: row.status === "pending" ? "amber" : row.status === "fired" ? "green" : "gray" }, row.status)), /* @__PURE__ */ React.createElement("td", { style: { whiteSpace: "pre-wrap", wordBreak: "break-word" } }, row.prompt), /* @__PURE__ */ React.createElement("td", null, row.status === "pending" && /* @__PURE__ */ React.createElement(SysConfirmButton, { label: "cancel", onConfirm: () => cancel(row) }))))))),
    /* @__PURE__ */ React.createElement("div", { style: { display: "flex", gap: 8, flexWrap: "wrap", alignItems: "flex-end" } }, !fixed && /* @__PURE__ */ React.createElement("select", { className: "sel-inline", value: target, onChange: (e) => setTarget(e.target.value) }, local.map((c) => /* @__PURE__ */ React.createElement("option", { key: c.slug, value: c.slug }, c.slug))), /* @__PURE__ */ React.createElement(
      "input",
      {
        className: "txt",
        style: { width: 170 },
        value: when,
        onChange: (e) => setWhen(e.target.value),
        placeholder: "in 30m / tomorrow 06:30 / 2026-10-01T09:00"
      }
    ), /* @__PURE__ */ React.createElement(
      "textarea",
      {
        className: "txt",
        style: { flex: "1 1 240px", minHeight: 40 },
        value: prompt,
        onChange: (e) => setPrompt(e.target.value),
        placeholder: "the prompt the cousin receives, marked as scheduled"
      }
    ), /* @__PURE__ */ React.createElement("button", { className: "btn primary", style: small, disabled: !target || !prompt.trim() || !when.trim(), onClick: add }, "schedule"))
  );
}
function SysOutboxPanel() {
  const [rows, setRows] = React.useState(null);
  const load = React.useCallback(async () => {
    const d = await apiGet("/api/system/outbox");
    setRows(d ? d.rows || [] : []);
  }, []);
  React.useEffect(() => {
    load();
    const id = setInterval(load, 15e3);
    return () => clearInterval(id);
  }, [load]);
  const tone = { pending: "amber", delivered: "green", gave_up: "red" };
  return /* @__PURE__ */ React.createElement(SysPanel, { title: "outbox", sub: "messages to external peers sent again under the same id until they land (up to 14 min)" }, rows === null ? /* @__PURE__ */ React.createElement("span", { className: "muted" }, "loading...") : rows.length === 0 ? /* @__PURE__ */ React.createElement("span", { className: "muted", style: { fontSize: 12 } }, "nothing kept: every message to an external peer was confirmed on its first try") : /* @__PURE__ */ React.createElement("div", { className: "table-scroll" }, /* @__PURE__ */ React.createElement("table", { className: "data" }, /* @__PURE__ */ React.createElement("thead", null, /* @__PURE__ */ React.createElement("tr", null, /* @__PURE__ */ React.createElement("th", null, "msg_id"), /* @__PURE__ */ React.createElement("th", null, "from"), /* @__PURE__ */ React.createElement("th", null, "to"), /* @__PURE__ */ React.createElement("th", null, "state"), /* @__PURE__ */ React.createElement("th", { className: "num" }, "tries"), /* @__PURE__ */ React.createElement("th", null, "last error"), /* @__PURE__ */ React.createElement("th", null, "message"))), /* @__PURE__ */ React.createElement("tbody", null, rows.map((r) => /* @__PURE__ */ React.createElement("tr", { key: r.id }, /* @__PURE__ */ React.createElement("td", { className: "mono", title: r.msg_id }, r.msg_id.slice(0, 8)), /* @__PURE__ */ React.createElement("td", { className: "mono" }, r.sender), /* @__PURE__ */ React.createElement("td", { className: "mono" }, r.dest), /* @__PURE__ */ React.createElement("td", null, /* @__PURE__ */ React.createElement(Pill, { tone: tone[r.state] || "gray" }, r.state.replace("_", " "))), /* @__PURE__ */ React.createElement("td", { className: "num" }, r.attempts), /* @__PURE__ */ React.createElement("td", { style: { wordBreak: "break-word" } }, r.last_error || ""), /* @__PURE__ */ React.createElement("td", { style: { whiteSpace: "pre-wrap", wordBreak: "break-word" } }, r.message.length > 160 ? r.message.slice(0, 157) + "..." : r.message)))))));
}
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
  React.useEffect(() => {
    load();
  }, [load]);
  const add = async () => {
    if (pw !== pw2) {
      setMsg({ ok: false, text: "the passwords differ" });
      return;
    }
    const body = { name, password: pw };
    setPw("");
    setPw2("");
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
    setRemoveFor(null);
    setTyped("");
    load();
  };
  const small = { fontSize: 10, padding: "2px 8px", minHeight: 18 };
  const users = st && st.users || [];
  return /* @__PURE__ */ React.createElement(SysPanel, { title: "console users", sub: st && !st.configured ? "auth not configured: the network guard is the only boundary" : "passwords are write-only" }, /* @__PURE__ */ React.createElement(SysNote, { msg }), users.length > 0 && /* @__PURE__ */ React.createElement("table", { className: "data sys-users" }, /* @__PURE__ */ React.createElement("thead", null, /* @__PURE__ */ React.createElement("tr", null, /* @__PURE__ */ React.createElement("th", null, "user"), /* @__PURE__ */ React.createElement("th", null))), /* @__PURE__ */ React.createElement("tbody", null, users.map((u) => /* @__PURE__ */ React.createElement("tr", { key: u }, /* @__PURE__ */ React.createElement("td", { className: "mono" }, u, st.me === u && /* @__PURE__ */ React.createElement("span", { className: "muted" }, " (you)")), /* @__PURE__ */ React.createElement("td", { style: { display: "flex", gap: 6, flexWrap: "wrap", alignItems: "center" } }, st.me !== u && resetFor !== u && /* @__PURE__ */ React.createElement("button", { className: "btn", style: small, onClick: () => setResetFor(u) }, "reset password"), resetFor === u && /* @__PURE__ */ React.createElement(
    SysPasswordReset,
    {
      user: u,
      onCancel: () => setResetFor(null),
      onSubmit: (v) => reset(u, v)
    }
  ), st.me !== u && users.length > 1 && removeFor !== u && /* @__PURE__ */ React.createElement("button", { className: "btn danger", style: small, onClick: () => {
    setRemoveFor(u);
    setTyped("");
  } }, "remove"), removeFor === u && /* @__PURE__ */ React.createElement(React.Fragment, null, /* @__PURE__ */ React.createElement(
    "input",
    {
      className: "txt",
      style: { width: 150 },
      value: typed,
      onChange: (e) => setTyped(e.target.value),
      placeholder: `type ${u} to confirm`,
      autoComplete: "off"
    }
  ), /* @__PURE__ */ React.createElement("button", { className: "btn danger", style: small, disabled: typed !== u, onClick: () => remove(u) }, "remove ", u), /* @__PURE__ */ React.createElement("button", { className: "btn", style: small, onClick: () => setRemoveFor(null) }, "cancel")), st.me === u && /* @__PURE__ */ React.createElement("span", { className: "muted", style: { fontSize: 11 } }, "change your own password in Settings")))))), /* @__PURE__ */ React.createElement("div", { style: { display: "flex", gap: 8, flexWrap: "wrap" } }, /* @__PURE__ */ React.createElement("input", { className: "txt", style: { width: 150 }, value: name, onChange: (e) => setName(e.target.value), placeholder: "new user", autoComplete: "off" }), /* @__PURE__ */ React.createElement("input", { className: "txt", style: { width: 170 }, type: "password", value: pw, onChange: (e) => setPw(e.target.value), placeholder: "password (8+)", autoComplete: "new-password" }), /* @__PURE__ */ React.createElement("input", { className: "txt", style: { width: 170 }, type: "password", value: pw2, onChange: (e) => setPw2(e.target.value), placeholder: "again", autoComplete: "new-password" }), /* @__PURE__ */ React.createElement("button", { className: "btn primary", style: small, disabled: !name || !pw || !pw2, onClick: add }, "add user")), st && !st.configured && /* @__PURE__ */ React.createElement("span", { className: "hint", style: { fontSize: 11, color: "var(--fg-3)" } }, "the first user closes the console to everyone without a session; this browser is logged in as that user."));
}
function SysPasswordReset({ user, onSubmit, onCancel }) {
  const [pw, setPw] = React.useState("");
  const [pw2, setPw2] = React.useState("");
  const [err, setErr] = React.useState(null);
  const small = { fontSize: 10, padding: "2px 8px", minHeight: 18 };
  const send = () => {
    if (!pw || !pw2) return;
    if (pw !== pw2) {
      setErr("the passwords differ");
      return;
    }
    const value = pw;
    setPw("");
    setPw2("");
    setErr(null);
    onSubmit(value);
  };
  return /* @__PURE__ */ React.createElement("span", { style: { display: "inline-flex", gap: 6, flexWrap: "wrap", alignItems: "center" } }, /* @__PURE__ */ React.createElement(
    "input",
    {
      className: "txt",
      style: { width: 160 },
      type: "password",
      value: pw,
      autoFocus: true,
      autoComplete: "new-password",
      placeholder: `new password for ${user} (8+)`,
      onChange: (e) => setPw(e.target.value)
    }
  ), /* @__PURE__ */ React.createElement(
    "input",
    {
      className: "txt",
      style: { width: 120 },
      type: "password",
      value: pw2,
      autoComplete: "new-password",
      placeholder: "again",
      onChange: (e) => setPw2(e.target.value),
      onKeyDown: (e) => {
        if (e.key === "Enter") send();
      }
    }
  ), /* @__PURE__ */ React.createElement("button", { className: "btn primary", style: small, disabled: !pw || !pw2, onClick: send }, "reset"), /* @__PURE__ */ React.createElement("button", { className: "btn", style: small, onClick: () => {
    setPw("");
    setPw2("");
    onCancel();
  } }, "cancel"), err && /* @__PURE__ */ React.createElement("span", { className: "pill red" }, err));
}
const SYS_BACKUP_KEY = "console_system_backup_dest";
function SysBackupPanel({ cousins }) {
  const local = (cousins || []).filter((c) => !c.remote && c.type !== "remote").map((c) => c.slug).sort();
  const [dest, setDest] = React.useState(() => {
    try {
      return localStorage.getItem(SYS_BACKUP_KEY) || "";
    } catch (_e) {
      return "";
    }
  });
  const [pick, setPick] = React.useState(null);
  const [msg, setMsg] = React.useState(null);
  const [started, setStarted] = React.useState([]);
  const chosen = pick || local;
  const toggle = (slug) => {
    const cur = new Set(chosen);
    if (cur.has(slug)) cur.delete(slug);
    else cur.add(slug);
    setPick([...cur].sort());
  };
  const run = async () => {
    try {
      localStorage.setItem(SYS_BACKUP_KEY, dest);
    } catch (_e) {
    }
    const res = await sysSend("POST", "/api/system/backup", { dest, slugs: pick ? chosen : "all" });
    if (!res.ok) {
      setMsg({ ok: false, text: res.d.error || `HTTP ${res.status}` });
      return;
    }
    const busy = Object.entries(res.d.busy || {});
    setMsg({ ok: true, text: `backing up ${Object.keys(res.d.ops).length} into ${res.d.dest}` + (busy.length ? `; busy: ${busy.map(([s]) => s).join(", ")}` : "") });
    setStarted(Object.keys(res.d.ops));
  };
  const small = { fontSize: 10, padding: "2px 8px", minHeight: 18 };
  return /* @__PURE__ */ React.createElement(SysPanel, { title: "backup", sub: "cousin-backup: databases, memory and core files" }, /* @__PURE__ */ React.createElement("div", { className: "field" }, /* @__PURE__ */ React.createElement("label", null, "destination"), /* @__PURE__ */ React.createElement("input", { className: "txt", value: dest, onChange: (e) => setDest(e.target.value), placeholder: "/an/absolute/directory" }), /* @__PURE__ */ React.createElement("span", { className: "hint" }, "absolute, an existing directory the console can write; never inside the install's cousins/, config/ or .secrets/. Each cousin lands in <dest>/<slug>/<date>/.")), /* @__PURE__ */ React.createElement("div", { style: { display: "flex", gap: 10, flexWrap: "wrap" } }, local.map((slug) => /* @__PURE__ */ React.createElement("label", { key: slug, className: "mono", style: { fontSize: 11 } }, /* @__PURE__ */ React.createElement("input", { type: "checkbox", checked: chosen.includes(slug), onChange: () => toggle(slug) }), " ", slug))), /* @__PURE__ */ React.createElement("div", null, /* @__PURE__ */ React.createElement("button", { className: "btn primary", style: small, disabled: !dest.trim() || !chosen.length, onClick: run }, "back up now")), /* @__PURE__ */ React.createElement(SysNote, { msg }), started.map((slug) => /* @__PURE__ */ React.createElement("div", { key: slug }, /* @__PURE__ */ React.createElement("span", { className: "mono", style: { fontSize: 11 } }, slug), /* @__PURE__ */ React.createElement(LongOpStatus, { slug, kind: "backup" }))));
}
function SysStandbyPanel({ cousins }) {
  const local = (cousins || []).filter((c) => !c.remote && c.type !== "remote" && c.type !== "worker").map((c) => c.slug).sort();
  const [slug, setSlug] = React.useState("");
  const [data, setData] = React.useState(null);
  const [form, setForm] = React.useState({ target: "", every_minutes: 15, secrets: false, best_effort: false });
  const [confirm, setConfirm] = React.useState("");
  const [msg, setMsg] = React.useState(null);
  const [op] = useLongOp(slug);
  const small = { fontSize: 10, padding: "2px 8px", minHeight: 18 };
  const load = React.useCallback(async () => {
    if (!slug) {
      setData(null);
      return;
    }
    const d = await apiGet(`/api/cousins/${slug}/standby`);
    setData(d);
    if (d && d.settings) setForm(d.settings);
  }, [slug]);
  React.useEffect(() => {
    load();
  }, [load, op && op.status]);
  const act = async (path, body) => {
    const res = await sysSend("POST", path, body || {});
    setConfirm("");
    setMsg(res.ok ? res.d.mirror ? { ok: true, text: `no more syncs; the mirror stays in ${res.d.mirror}` } : null : { ok: false, text: res.d.error || `HTTP ${res.status}` });
    load();
  };
  const on = data && data.settings, last = data && data.status || {};
  const busy = op && op.status === "running";
  const [kept, setKept] = React.useState(null);
  const [keptOp, setKeptOp] = React.useState(null);
  const loadKept = React.useCallback(async () => setKept(await apiGet("/api/system/standbys")), []);
  React.useEffect(() => {
    loadKept();
  }, [loadKept]);
  const follow = async (name) => {
    const d = await apiGet(`/api/system/standbys/${name}/op`);
    if (d) setKeptOp({ slug: name, ...d.op });
    if (!d || d.op && d.op.status === "running") setTimeout(() => follow(name), 1e3);
    else loadKept();
  };
  const promote = async (row, force) => {
    const res = await sysSend("POST", `/api/system/standbys/${row.slug}/promote`, { force });
    if (res.ok) follow(row.slug);
    else setKeptOp({ slug: row.slug, status: "failed", error: res.d.error || `HTTP ${res.status}` });
  };
  return /* @__PURE__ */ React.createElement(SysPanel, { title: "standby", sub: "cousin-standby: a copy of a cousin on another machine, ready to take over" }, /* @__PURE__ */ React.createElement("div", { className: "field" }, /* @__PURE__ */ React.createElement("label", null, "cousin"), /* @__PURE__ */ React.createElement("select", { className: "sel", "aria-label": "cousin with a standby", value: slug, onChange: (e) => {
    setSlug(e.target.value);
    setMsg(null);
    setForm({ target: "", every_minutes: 15, secrets: false, best_effort: false });
  } }, /* @__PURE__ */ React.createElement("option", { value: "" }, "a cousin"), local.map((s) => /* @__PURE__ */ React.createElement("option", { key: s, value: s }, s)))), slug && data && /* @__PURE__ */ React.createElement(React.Fragment, null, data.error && /* @__PURE__ */ React.createElement("div", { className: "longop-error" }, data.error), /* @__PURE__ */ React.createElement("div", { className: "field" }, /* @__PURE__ */ React.createElement("label", null, "the other machine"), /* @__PURE__ */ React.createElement("input", { className: "txt", "aria-label": "ssh destination", value: form.target, onChange: (e) => setForm({ ...form, target: e.target.value }), placeholder: "user@host" }), /* @__PURE__ */ React.createElement("span", { className: "hint" }, "an ssh destination this machine logs in to without a password; it needs python3 and git")), /* @__PURE__ */ React.createElement("label", { style: { fontSize: 11 } }, "every ", /* @__PURE__ */ React.createElement(
    "input",
    {
      className: "txt",
      type: "number",
      min: "5",
      max: "10080",
      "aria-label": "minutes between syncs",
      style: { width: 80 },
      value: form.every_minutes,
      onChange: (e) => setForm({ ...form, every_minutes: Number(e.target.value) })
    }
  ), " minutes"), /* @__PURE__ */ React.createElement("label", { style: { fontSize: 11 } }, /* @__PURE__ */ React.createElement("input", { type: "checkbox", checked: form.secrets, onChange: (e) => setForm({ ...form, secrets: e.target.checked }) }), " keep its secrets there too (not encrypted)"), /* @__PURE__ */ React.createElement("label", { style: { fontSize: 11 } }, /* @__PURE__ */ React.createElement("input", { type: "checkbox", checked: form.best_effort, onChange: (e) => setForm({ ...form, best_effort: e.target.checked }) }), " that machine is not always on (no fault until the copy is a week old)"), /* @__PURE__ */ React.createElement("div", { style: { display: "flex", gap: 8, flexWrap: "wrap" } }, /* @__PURE__ */ React.createElement("button", { className: "btn primary", style: small, disabled: busy || !form.target.trim(), onClick: () => act(`/api/cousins/${slug}/standby`, form) }, on ? "save and sync" : "set up"), op && op.kind === "standby" && op.status === "failed" && (op.error || "").includes("--replace") && /* @__PURE__ */ React.createElement("button", { className: "btn", style: small, onClick: () => act(`/api/cousins/${slug}/standby`, { ...form, replace: true }) }, slug, " lives here now: set the old mirror aside"), on && /* @__PURE__ */ React.createElement("button", { className: "btn", style: small, disabled: busy, onClick: () => act(`/api/cousins/${slug}/standby/sync`) }, "sync now"), on && /* @__PURE__ */ React.createElement("button", { className: "btn", style: small, disabled: busy, onClick: () => act(`/api/cousins/${slug}/standby/off`) }, "turn off")), on && last.synced_at && /* @__PURE__ */ React.createElement("div", { "data-standby-status": "", style: { fontSize: 12 } }, /* @__PURE__ */ React.createElement(StatePill, { state: last.ok ? "done" : "failed" }), " synced ", fmtAgo(Date.now() / 1e3 - last.synced_at), " to ", last.host || last.target, ": ", last.files, " of ", last.total_files, " files, ", (last.bytes / 1e6).toFixed(1), " MB, ", last.seconds, " s", last.error && /* @__PURE__ */ React.createElement("div", { className: "longop-error" }, last.error), last.warning && /* @__PURE__ */ React.createElement("div", { className: "hint" }, last.warning), (last.missing_secrets || []).length > 0 && /* @__PURE__ */ React.createElement("div", { className: "hint" }, "secrets not kept there: ", last.missing_secrets.join(", "))), on && /* @__PURE__ */ React.createElement("div", { style: { display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" } }, /* @__PURE__ */ React.createElement("input", { className: "txt", style: { width: 160 }, "aria-label": "slug to confirm the handover", value: confirm, onChange: (e) => setConfirm(e.target.value), placeholder: `type ${slug}` }), /* @__PURE__ */ React.createElement("button", { className: "btn", style: small, disabled: busy || confirm !== slug, onClick: () => act(`/api/cousins/${slug}/standby/handover`, { confirm }) }, "hand over"), /* @__PURE__ */ React.createElement("span", { className: "hint" }, "stops ", slug, " here and starts it there")), /* @__PURE__ */ React.createElement(LongOpStatus, { slug, kind: "standby" }), /* @__PURE__ */ React.createElement(LongOpStatus, { slug, kind: "handover" })), /* @__PURE__ */ React.createElement(SysNote, { msg }), kept && kept.mirrors.length > 0 && /* @__PURE__ */ React.createElement("div", { className: "field", "data-standby-mirrors": "" }, /* @__PURE__ */ React.createElement("label", null, "kept here for other machines"), kept.mirrors.map((row) => row.error ? /* @__PURE__ */ React.createElement("div", { key: row.slug, className: "longop-error" }, row.slug, ": ", row.error) : /* @__PURE__ */ React.createElement("div", { key: row.slug, style: { display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center", fontSize: 12 } }, /* @__PURE__ */ React.createElement("b", null, row.name), /* @__PURE__ */ React.createElement("span", null, "from ", row.source.host, ", synced ", fmtAgo(Date.now() / 1e3 - row.synced_ts), ", framework ", row.version), row.promoted && !row.promoted.done && /* @__PURE__ */ React.createElement("span", { className: "pill" }, "a promote began ", row.promoted.at, " and is not finished"), row.promoted && row.promoted.done ? /* @__PURE__ */ React.createElement("span", { className: "pill" }, "promoted ", row.promoted.at) : /* @__PURE__ */ React.createElement(React.Fragment, null, /* @__PURE__ */ React.createElement("button", { className: "btn", style: small, onClick: () => promote(row, false) }, "promote"), keptOp && keptOp.slug === row.slug && keptOp.status === "failed" && (keptOp.error || "").includes("--force") && /* @__PURE__ */ React.createElement("button", { className: "btn", style: small, onClick: () => promote(row, true) }, "the original is stopped: promote anyway"))))), keptOp && /* @__PURE__ */ React.createElement("div", { "data-standby-promote": "" }, /* @__PURE__ */ React.createElement(StatePill, { state: keptOp.status }), " ", keptOp.error || `${keptOp.slug}: ${keptOp.status === "done" ? "it lives here now" : "promoting"}`, keptOp.result && keptOp.result.warning && /* @__PURE__ */ React.createElement("div", { className: "longop-error" }, keptOp.result.warning)));
}
function SysMovePanel({ cousins }) {
  const local = (cousins || []).filter((c) => !c.remote && c.type !== "remote").map((c) => c.slug).sort();
  const [slug, setSlug] = React.useState("");
  const [dest, setDest] = React.useState("");
  const [secrets, setSecrets] = React.useState(false);
  const [pw, setPw] = React.useState("");
  const [msg, setMsg] = React.useState(null);
  const [op] = useLongOp(slug);
  const small = { fontSize: 10, padding: "2px 8px", minHeight: 18 };
  const write = async () => {
    const res = await sysSend("POST", `/api/cousins/${slug}/export`, { dest, ...secrets ? { passphrase: pw } : {} });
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
  React.useEffect(() => () => {
    here.current = false;
  }, []);
  const follow = async (name, failed = 0) => {
    const d = await apiGet(`/api/system/import/${name}/op`);
    if (!here.current) return;
    if (d) setInOp(d.op);
    if (!d && failed >= 9) {
      setInMsg({ ok: false, text: "the console does not answer; look again later" });
      return;
    }
    if (!d || d.op && d.op.status === "running") setTimeout(() => follow(name, d ? 0 : failed + 1), 1e3);
  };
  const take = async () => {
    const res = await sysSend("POST", "/api/system/import", { file, start, ...filePw ? { passphrase: filePw } : {} });
    setFilePw("");
    if (!res.ok) {
      setInMsg({ ok: false, text: res.d.error || `HTTP ${res.status}` });
      return;
    }
    setInMsg(null);
    setAbout(null);
    follow(about.slug);
  };
  return /* @__PURE__ */ React.createElement(SysPanel, { title: "move a cousin", sub: "cousin-export, cousin-import: a cousin and the framework as one file" }, /* @__PURE__ */ React.createElement("div", { className: "field" }, /* @__PURE__ */ React.createElement("label", null, "write a file"), /* @__PURE__ */ React.createElement("select", { className: "sel", "aria-label": "cousin to export", value: slug, onChange: (e) => {
    setSlug(e.target.value);
    setMsg(null);
  } }, /* @__PURE__ */ React.createElement("option", { value: "" }, "a cousin"), local.map((s) => /* @__PURE__ */ React.createElement("option", { key: s, value: s }, s))), /* @__PURE__ */ React.createElement("input", { className: "txt", "aria-label": "folder for the file", value: dest, onChange: (e) => setDest(e.target.value), placeholder: "/an/absolute/directory" }), /* @__PURE__ */ React.createElement("span", { className: "hint" }, "The cousin keeps running. The file holds its memory and chat: keep it private. On the other machine: python3 <file>")), /* @__PURE__ */ React.createElement("label", { style: { fontSize: 11 } }, /* @__PURE__ */ React.createElement("input", { type: "checkbox", checked: secrets, onChange: (e) => setSecrets(e.target.checked) }), " carry its secrets, encrypted"), secrets && /* @__PURE__ */ React.createElement("input", { className: "txt", type: "password", autoComplete: "new-password", value: pw, onChange: (e) => setPw(e.target.value), placeholder: "passphrase (12 characters or more)" }), /* @__PURE__ */ React.createElement("div", null, /* @__PURE__ */ React.createElement("button", { className: "btn primary", style: small, disabled: !slug || !dest.trim() || secrets && pw.length < 12, onClick: write }, "write the file")), /* @__PURE__ */ React.createElement(SysNote, { msg }), slug && /* @__PURE__ */ React.createElement(LongOpStatus, { slug, kind: "export" }), done && /* @__PURE__ */ React.createElement("ul", { className: "hint", "data-export-report": "" }, done.report.map((line) => /* @__PURE__ */ React.createElement("li", { key: line }, line))), /* @__PURE__ */ React.createElement("div", { className: "field" }, /* @__PURE__ */ React.createElement("label", null, "take one in"), /* @__PURE__ */ React.createElement("input", { className: "txt", "aria-label": "file to import", value: file, onChange: (e) => {
    setFile(e.target.value);
    setAbout(null);
  }, placeholder: "/path/on/this/machine/wren-....pyz" }), /* @__PURE__ */ React.createElement("div", null, /* @__PURE__ */ React.createElement("button", { className: "btn", style: small, disabled: !file.trim(), onClick: look }, "look"))), about && /* @__PURE__ */ React.createElement("div", { "data-import-about": "" }, /* @__PURE__ */ React.createElement("div", { style: { fontSize: 12 } }, /* @__PURE__ */ React.createElement("b", null, about.name), " from ", about.host, ", ", about.created_at, ", framework ", about.version), about.exists && /* @__PURE__ */ React.createElement("span", { className: "pill red" }, "this install already has a cousin ", about.slug), about.missing_secrets.length > 0 && /* @__PURE__ */ React.createElement("div", { className: "hint" }, "secrets not in the file: ", about.missing_secrets.join(", ")), about.secrets && /* @__PURE__ */ React.createElement("input", { className: "txt", type: "password", autoComplete: "off", value: filePw, onChange: (e) => setFilePw(e.target.value), placeholder: "passphrase for its secrets (empty: leave them packed)" }), /* @__PURE__ */ React.createElement("label", { style: { fontSize: 11, display: "block" } }, /* @__PURE__ */ React.createElement("input", { type: "checkbox", checked: start, onChange: (e) => setStart(e.target.checked) }), " start it now: the original is stopped, or gone"), /* @__PURE__ */ React.createElement("button", { className: "btn primary", style: small, disabled: about.exists, onClick: take }, "import ", about.slug)), /* @__PURE__ */ React.createElement(SysNote, { msg: inMsg }), inOp && /* @__PURE__ */ React.createElement("div", { "data-import-op": "" }, /* @__PURE__ */ React.createElement(StatePill, { state: inOp.status }), " ", inOp.error || inOp.result && `${inOp.result.home}: ${inOp.result.state}` || "importing", inOp.result && /* @__PURE__ */ React.createElement("ul", { className: "hint" }, inOp.result.notes.map((n) => /* @__PURE__ */ React.createElement("li", { key: n }, n)), inOp.result.skills.length > 0 && /* @__PURE__ */ React.createElement("li", null, "skills to approve here: ", inOp.result.skills.join(", ")))));
}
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
  React.useEffect(() => {
    load();
  }, [load]);
  if (!st) return /* @__PURE__ */ React.createElement(SysPanel, { title: "agent defaults" }, failed ? /* @__PURE__ */ React.createElement(SysNote, { msg: { ok: false, text: "the console did not answer /api/system/agent-defaults" } }) : /* @__PURE__ */ React.createElement("span", { className: "muted" }, "loading..."));
  const save = async () => {
    const body = { remove: [] };
    if (draft.default_model) body.default_model = draft.default_model;
    else body.remove.push("default_model");
    if (draft.default_effort) body.default_effort = draft.default_effort;
    else body.remove.push("default_effort");
    if (draft.commit_attribution !== "") body.commit_attribution = draft.commit_attribution === "true";
    else body.remove.push("commit_attribution");
    if (draft.thinking_display) body.thinking_display = draft.thinking_display;
    else body.remove.push("thinking_display");
    for (const key of ["connectors", "bundled_skills"]) {
      if (draft[key] !== "") body[key] = draft[key] === "true";
      else body.remove.push(key);
    }
    const off = draft.tools_off.split(/[\s,]+/).filter(Boolean);
    if (off.length) body.tools_off = off;
    else body.remove.push("tools_off");
    for (const key of ["background_commands_after_s", "background_tools_after_s"]) {
      if (draft[key] !== "") body[key] = Number(draft[key]);
      else body.remove.push(key);
    }
    const res = await sysSend("POST", "/api/system/agent-defaults", body);
    setMsg(res.ok ? { ok: true, text: "saved to config/harness.toml" } : { ok: false, text: res.d.error || `HTTP ${res.status}` });
    if (res.ok) load();
  };
  const src = (key) => /* @__PURE__ */ React.createElement("span", { className: "hint" }, "now ", JSON.stringify(st.values[key].value), " · ", st.values[key].source);
  return /* @__PURE__ */ React.createElement(SysPanel, { title: "agent defaults", sub: "config/harness.toml [agent], install-wide" }, st.error && /* @__PURE__ */ React.createElement(SysNote, { msg: { ok: false, text: st.error } }), !st.exists && /* @__PURE__ */ React.createElement(SysNote, { msg: { ok: false, text: "config/harness.toml is absent: copy an example file first" } }), /* @__PURE__ */ React.createElement("div", { className: "field" }, /* @__PURE__ */ React.createElement("label", null, "default_model"), /* @__PURE__ */ React.createElement(
    "input",
    {
      className: "txt",
      list: "sys-model-list",
      value: draft.default_model || "",
      onChange: (e) => setDraft({ ...draft, default_model: e.target.value }),
      placeholder: "unset"
    }
  ), /* @__PURE__ */ React.createElement("datalist", { id: "sys-model-list" }, (st.choices.models || []).map((m) => /* @__PURE__ */ React.createElement("option", { key: m, value: m }))), src("default_model")), /* @__PURE__ */ React.createElement("div", { className: "field" }, /* @__PURE__ */ React.createElement("label", null, "default_effort"), /* @__PURE__ */ React.createElement("select", { className: "sel", value: draft.default_effort || "", onChange: (e) => setDraft({ ...draft, default_effort: e.target.value }) }, /* @__PURE__ */ React.createElement("option", { value: "" }, "unset"), st.choices.effort.map((e) => /* @__PURE__ */ React.createElement("option", { key: e, value: e }, e))), src("default_effort")), /* @__PURE__ */ React.createElement("div", { className: "field" }, /* @__PURE__ */ React.createElement("label", null, "commit_attribution"), /* @__PURE__ */ React.createElement("select", { className: "sel", value: draft.commit_attribution, onChange: (e) => setDraft({ ...draft, commit_attribution: e.target.value }) }, /* @__PURE__ */ React.createElement("option", { value: "" }, "unset (built-in: true)"), /* @__PURE__ */ React.createElement("option", { value: "true" }, "true: the harness's own attribution"), /* @__PURE__ */ React.createElement("option", { value: "false" }, "false: no injected attribution")), src("commit_attribution"), /* @__PURE__ */ React.createElement("span", { className: "hint" }, "a cousin's own cousin.toml [agent] commit_attribution overrides this.")), /* @__PURE__ */ React.createElement("div", { className: "field" }, /* @__PURE__ */ React.createElement("label", null, "thinking_display"), /* @__PURE__ */ React.createElement("select", { className: "sel", value: draft.thinking_display || "", onChange: (e) => setDraft({ ...draft, thinking_display: e.target.value }) }, /* @__PURE__ */ React.createElement("option", { value: "" }, "unset (built-in: summarized)"), st.choices.thinking_display.map((t) => /* @__PURE__ */ React.createElement("option", { key: t, value: t }, t))), src("thinking_display"), /* @__PURE__ */ React.createElement("span", { className: "hint" }, "sdk cousins: summarized shows a summary of the reasoning, omitted only the notes between tool calls. The billing is the same. A cousin's own setting overrides this.")), /* @__PURE__ */ React.createElement("div", { className: "field" }, /* @__PURE__ */ React.createElement("label", null, "connectors"), /* @__PURE__ */ React.createElement("select", { className: "sel", value: draft.connectors, onChange: (e) => setDraft({ ...draft, connectors: e.target.value }) }, /* @__PURE__ */ React.createElement("option", { value: "" }, "unset (built-in: true)"), /* @__PURE__ */ React.createElement("option", { value: "true" }, "true: every sdk cousin gets its login's connectors"), /* @__PURE__ */ React.createElement("option", { value: "false" }, "false: only a cousin that turns them on")), src("connectors"), /* @__PURE__ */ React.createElement("span", { className: "hint" }, "sdk cousins: the claude.ai connectors (mail, calendar, drive). A cousin's own setting overrides this and the two below.")), /* @__PURE__ */ React.createElement("div", { className: "field" }, /* @__PURE__ */ React.createElement("label", null, "bundled_skills"), /* @__PURE__ */ React.createElement("select", { className: "sel", value: draft.bundled_skills, onChange: (e) => setDraft({ ...draft, bundled_skills: e.target.value }) }, /* @__PURE__ */ React.createElement("option", { value: "" }, "unset (built-in: true)"), /* @__PURE__ */ React.createElement("option", { value: "true" }, "true: the agent CLI's own skills load"), /* @__PURE__ */ React.createElement("option", { value: "false" }, "false: only the cousin's skills load")), src("bundled_skills"), /* @__PURE__ */ React.createElement("span", { className: "hint" }, "sdk cousins: turn these off together with the Workflow tool below. With that tool on, a session without them starts larger, not smaller.")), /* @__PURE__ */ React.createElement("div", { className: "field" }, /* @__PURE__ */ React.createElement("label", null, "tools_off"), /* @__PURE__ */ React.createElement(
    "input",
    {
      className: "txt",
      value: draft.tools_off,
      placeholder: "none, or names: Workflow ScheduleWakeup",
      onChange: (e) => setDraft({ ...draft, tools_off: e.target.value })
    }
  ), src("tools_off"), /* @__PURE__ */ React.createElement("span", { className: "hint" }, "sdk cousins: tools of the agent CLI a session starts without, by name. Every tool left in is read again on every call.")), ["background_commands_after_s", "background_tools_after_s"].map((key) => /* @__PURE__ */ React.createElement("div", { className: "field", key }, /* @__PURE__ */ React.createElement("label", null, key), /* @__PURE__ */ React.createElement(
    "input",
    {
      className: "txt",
      type: "number",
      min: "0",
      max: "600",
      step: "1",
      value: draft[key],
      placeholder: "unset (built-in: 30)",
      onChange: (e) => setDraft({ ...draft, [key]: e.target.value })
    }
  ), src(key), /* @__PURE__ */ React.createElement("span", { className: "hint" }, key === "background_commands_after_s" ? "sdk cousins: a shell command still running after this many seconds moves to the background, so a message that waits gets through. 0 leaves it to the CLI, which moves one when its timeout runs out (two minutes, or what the command asks for). A cousin's own setting overrides this." : "the same for a call to an MCP tool, where 0 is never. Give a cousin whose tool waits on purpose 0 in its own settings."))), /* @__PURE__ */ React.createElement("div", null, /* @__PURE__ */ React.createElement("button", { className: "btn primary", style: { fontSize: 10, padding: "2px 8px", minHeight: 18 }, disabled: !st.exists, onClick: save }, "save")), /* @__PURE__ */ React.createElement(SysNote, { msg }), /* @__PURE__ */ React.createElement(SysRestartOffer, { applies: st.applies }));
}
function sysFieldToInput(kind, value) {
  if (value === null || value === void 0) return "";
  if (kind === "list") return (value || []).join(", ");
  return String(value);
}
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
  if (kind === "list") return { value: t.split(",").map((s) => s.trim()).filter(Boolean) };
  return { value: t };
}
function SysTomlForm({ name, fields, values, onSaved, extraChanges }) {
  const sig = JSON.stringify([fields, values]);
  const initial = React.useMemo(() => Object.fromEntries(fields.map((f) => [f.label, sysFieldToInput(f.kind, values[f.label])])), [sig]);
  const [draft, setDraft] = React.useState(initial);
  const [msg, setMsg] = React.useState(null);
  React.useEffect(() => setDraft(initial), [initial]);
  const dirty = fields.filter((f) => draft[f.label] !== initial[f.label]);
  const save = async () => {
    const changes = [];
    for (const f of dirty) {
      const v = sysInputToValue(f.kind, draft[f.label], f.label);
      if (v.error) {
        setMsg({ ok: false, text: v.error + "; nothing saved" });
        return;
      }
      changes.push(v.remove ? { table: f.table, key: f.key, remove: true } : { table: f.table, key: f.key, value: v.value });
    }
    const res = await sysSend("POST", `/api/system/config/${name}`, { changes: changes.concat(extraChanges || []) });
    setMsg(res.ok ? { ok: true, text: "saved" } : { ok: false, text: res.d.error || `HTTP ${res.status}` });
    if (res.ok && onSaved) onSaved(res.d.file);
  };
  return /* @__PURE__ */ React.createElement(React.Fragment, null, /* @__PURE__ */ React.createElement("div", { style: { display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: 10 } }, fields.map((f) => /* @__PURE__ */ React.createElement("div", { key: f.label, className: "field" }, /* @__PURE__ */ React.createElement("label", null, f.label), f.kind === "bool" ? /* @__PURE__ */ React.createElement("select", { className: "sel", value: draft[f.label], onChange: (e) => setDraft({ ...draft, [f.label]: e.target.value }) }, /* @__PURE__ */ React.createElement("option", { value: "" }, "unset"), /* @__PURE__ */ React.createElement("option", { value: "true" }, "true"), /* @__PURE__ */ React.createElement("option", { value: "false" }, "false")) : /* @__PURE__ */ React.createElement(
    "input",
    {
      className: "txt",
      value: draft[f.label],
      placeholder: f.placeholder || "unset",
      onChange: (e) => setDraft({ ...draft, [f.label]: e.target.value })
    }
  ), f.hint && /* @__PURE__ */ React.createElement("span", { className: "hint" }, f.hint)))), /* @__PURE__ */ React.createElement("div", null, /* @__PURE__ */ React.createElement(
    "button",
    {
      className: "btn primary",
      style: { fontSize: 10, padding: "2px 8px", minHeight: 18 },
      disabled: !dirty.length && !(extraChanges || []).length,
      onClick: save
    },
    "save"
  )), /* @__PURE__ */ React.createElement(SysNote, { msg }));
}
function SysFileHead({ file }) {
  return /* @__PURE__ */ React.createElement("div", { className: "mono", style: { fontSize: 11, color: "var(--fg-3)" } }, file.path, " · ", file.exists ? "present" : "absent (saving creates it)", file.error && /* @__PURE__ */ React.createElement("div", { style: { marginTop: 4 } }, /* @__PURE__ */ React.createElement(Pill, { tone: "red" }, "error"), " ", file.error));
}
function SysMediaKey({ k, target, kind, secret, clear }) {
  if (k.key && k.key.per_cousin) {
    const missing = k.key.missing || [];
    return /* @__PURE__ */ React.createElement("div", { className: "field" }, /* @__PURE__ */ React.createElement("label", null, "key (sent as Bearer): one file per cousin"), /* @__PURE__ */ React.createElement("span", { className: "hint mono" }, "key_file = ", k.key_file), /* @__PURE__ */ React.createElement("span", { className: "hint" }, /* @__PURE__ */ React.createElement(Pill, { tone: missing.length ? "amber" : "green" }, k.key.present, " of ", k.key.total), " ", "cousins have their key", missing.length ? `; missing: ${missing.join(", ")}` : "", ". Each key is written by whoever issues it, not here."));
  }
  return /* @__PURE__ */ React.createElement("div", { className: "field" }, /* @__PURE__ */ React.createElement("label", null, "key (sent as Bearer)"), /* @__PURE__ */ React.createElement(
    SecretField,
    {
      status: k.key || { set: false },
      placeholder: `paste the ${kind} provider key`,
      onSubmit: (v) => secret(target, v),
      hint: k.key_file ? `key_file = ${k.key_file}` : "stored under config/media-keys/"
    }
  ), k.key && k.key.error && /* @__PURE__ */ React.createElement("span", { className: "hint" }, k.key.error), k.key_file && /* @__PURE__ */ React.createElement("div", null, /* @__PURE__ */ React.createElement(SysConfirmButton, { label: "clear key", onConfirm: () => clear(target) })));
}
function SysMediaEditor({ file, reload }) {
  const [msg, setMsg] = React.useState(null);
  const [newName, setNewName] = React.useState({});
  const fieldsFor = (kind, table) => [
    { table, key: "url", label: "url", kind: "url", placeholder: "http(s)://... (unset: off)" },
    { table, key: "model", label: "model", kind: "str" },
    { table, key: "timeout_s", label: "timeout_s", kind: "num", placeholder: kind === "transcribe" ? "300" : "120" }
  ].concat(kind === "transcribe" && table === kind ? [
    { table, key: "language", label: "language", kind: "str", placeholder: "auto (or da, en, it...)" },
    { table, key: "prompt", label: "prompt", kind: "str", hint: "words to expect: names, places" }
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
  return /* @__PURE__ */ React.createElement(SysPanel, { title: "media", sub: "config/media.toml: image, voice, video providers (a default, and named ones a cousin picks with --provider), and transcribe (speech to text for Telegram voice notes and chat voice messages)" }, /* @__PURE__ */ React.createElement(SysFileHead, { file }), /* @__PURE__ */ React.createElement(SysNote, { msg }), ["image", "voice", "video", "transcribe"].map((kind) => {
    const k = file.kinds[kind] || {};
    const named = k.providers || {};
    const typed = (newName[kind] || "").trim();
    return /* @__PURE__ */ React.createElement("div", { key: kind, style: { borderTop: "1px solid var(--line-soft)", paddingTop: 8 } }, /* @__PURE__ */ React.createElement("div", { style: { display: "flex", gap: 8, alignItems: "center" } }, /* @__PURE__ */ React.createElement("span", { className: "eyebrow" }, kind), /* @__PURE__ */ React.createElement(Pill, { tone: k.url ? "green" : "gray" }, k.url ? "default on" : "default off"), /* @__PURE__ */ React.createElement("span", { style: { flex: 1 } }), file.kinds[kind] && /* @__PURE__ */ React.createElement(SysConfirmButton, { label: `remove [${kind}]`, onConfirm: () => remove(kind) })), /* @__PURE__ */ React.createElement(SysTomlForm, { name: "media", fields: fieldsFor(kind, kind), values: k, onSaved: reload }), /* @__PURE__ */ React.createElement(SysMediaKey, { k, target: kind, kind, secret, clear }), kind !== "transcribe" && /* @__PURE__ */ React.createElement("div", { style: { marginLeft: 12, display: "flex", flexDirection: "column", gap: 8 } }, Object.keys(named).map((n) => {
      const table = `${kind}.providers.${n}`;
      return /* @__PURE__ */ React.createElement("div", { key: n, "data-media-provider": table, style: { borderLeft: "2px solid var(--line-soft)", paddingLeft: 8 } }, /* @__PURE__ */ React.createElement("div", { style: { display: "flex", gap: 8, alignItems: "center" } }, /* @__PURE__ */ React.createElement("span", { className: "mono", style: { fontSize: 11 } }, kind, " --provider ", n), /* @__PURE__ */ React.createElement("span", { style: { flex: 1 } }), /* @__PURE__ */ React.createElement(SysConfirmButton, { label: `remove [${table}]`, onConfirm: () => remove(table) })), /* @__PURE__ */ React.createElement(SysTomlForm, { name: "media", fields: fieldsFor(kind, table), values: named[n], onSaved: reload }), /* @__PURE__ */ React.createElement(SysMediaKey, { k: named[n], target: table, kind, secret, clear }));
    }), /* @__PURE__ */ React.createElement("div", { className: "field" }, /* @__PURE__ */ React.createElement("label", null, "add a named ", kind, " provider"), /* @__PURE__ */ React.createElement(
      "input",
      {
        className: "txt",
        value: newName[kind] || "",
        placeholder: "a name, e.g. grok",
        onChange: (e) => setNewName({ ...newName, [kind]: e.target.value })
      }
    ), typed && !NAME_RE.test(typed) && /* @__PURE__ */ React.createElement("span", { className: "hint" }, "a name is lowercase letters, digits, - or _")), typed && NAME_RE.test(typed) && !named[typed] && /* @__PURE__ */ React.createElement(
      SysTomlForm,
      {
        name: "media",
        fields: fieldsFor(kind, `${kind}.providers.${typed}`),
        values: {},
        onSaved: () => {
          setNewName({ ...newName, [kind]: "" });
          reload();
        }
      }
    )));
  }), /* @__PURE__ */ React.createElement(SysRestartOffer, { applies: file.applies, restart: file.restart }));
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
  { table: "recall", key: "top", label: "recall.top", kind: "int", placeholder: "3" }
];
const SYS_HIVE_FIELDS = [
  { table: "", key: "enabled", label: "enabled", kind: "bool" },
  { table: "", key: "public_url", label: "public_url", kind: "url", hint: "the queen as nodes reach it; required when enabled" },
  { table: "", key: "checkin_seconds", label: "checkin_seconds", kind: "int", placeholder: "60" },
  { table: "", key: "home_cousin", label: "home_cousin", kind: "str", hint: "the local cousin a node's tell-home reaches" }
];
function SysPlainTomlEditor({ title, sub, name, file, fields, reload }) {
  return /* @__PURE__ */ React.createElement(SysPanel, { title, sub }, /* @__PURE__ */ React.createElement(SysFileHead, { file }), /* @__PURE__ */ React.createElement(SysTomlForm, { name, fields, values: file.values || {}, onSaved: reload }), /* @__PURE__ */ React.createElement(SysRestartOffer, { applies: file.applies, restart: file.restart }));
}
const SYS_CONSOLE_TLS_FIELDS = [
  { table: "tls", key: "cert", label: "tls.cert", kind: "str", placeholder: ".secrets/console-tls/tls.crt", hint: "the PEM certificate chain, a path under the root" },
  { table: "tls", key: "key", label: "tls.key", kind: "str", placeholder: ".secrets/console-tls/tls.key", hint: "the PEM private key, a path under the root; never shown" },
  { table: "tls", key: "port", label: "tls.port", kind: "int", placeholder: "8443", hint: "the https listener's port" },
  { table: "tls", key: "redirect_http", label: "tls.redirect_http", kind: "bool", hint: "send plain http from other hosts to https (loopback stays plain)" }
];
function sysWhen(epoch) {
  return epoch ? new Date(epoch * 1e3).toLocaleString() : "never";
}
function SysTlsRunning({ running }) {
  if (!running) {
    return /* @__PURE__ */ React.createElement("span", { className: "hint" }, "this console serves no https now: it reads [tls] when it starts");
  }
  const days = running.not_after_epoch ? Math.floor((running.not_after_epoch * 1e3 - Date.now()) / 864e5) : null;
  return /* @__PURE__ */ React.createElement("div", { className: "field", "data-tls-running": true }, /* @__PURE__ */ React.createElement("label", null, "serving now"), /* @__PURE__ */ React.createElement("span", { className: "mono", style: { fontSize: 11 } }, running.url, " · ", running.subject_cn || "(no common name)", (running.sans || []).length ? ` · names: ${running.sans.join(", ")}` : ""), /* @__PURE__ */ React.createElement("span", { className: "hint" }, /* @__PURE__ */ React.createElement(Pill, { tone: running.expired ? "red" : days !== null && days < 14 ? "amber" : "green" }, running.expired ? "expired" : days !== null ? `${days} days left` : "expiry unknown"), " ", "until ", running.not_after || "?", running.self_signed ? " · self-signed: a browser warns unless it trusts it" : running.issuer_cn ? ` · issued by ${running.issuer_cn}` : ""), /* @__PURE__ */ React.createElement("span", { className: "hint" }, /* @__PURE__ */ React.createElement(Pill, { tone: running.key_matches === false ? "red" : "green" }, running.key_matches === false ? "key does not match" : "key matches"), " ", "loaded ", sysWhen(running.loaded_at), " · checked ", sysWhen(running.checked_at), " (every ", running.poll_seconds, " s, or on SIGHUP)"), running.error && /* @__PURE__ */ React.createElement("span", { className: "hint" }, /* @__PURE__ */ React.createElement(Pill, { tone: "red" }, "not reloaded"), " ", running.error, "; the certificate above keeps serving"));
}
function SysConsoleTlsEditor({ file, reload }) {
  const [msg, setMsg] = React.useState(null);
  const remove = async () => {
    const res = await sysSend("POST", "/api/system/config/console", { changes: [], remove_tables: ["tls"] });
    setMsg(res.ok ? { ok: true, text: "[tls] removed: plain http only after the restart" } : { ok: false, text: res.d.error || "refused" });
    reload();
  };
  const has = Object.values(file.values || {}).some((v) => v !== null && v !== void 0);
  return /* @__PURE__ */ React.createElement(
    SysPanel,
    {
      title: "console https",
      sub: "config/console.toml: the console's own https listener",
      right: has && /* @__PURE__ */ React.createElement(SysConfirmButton, { label: "remove [tls]", onConfirm: remove })
    },
    /* @__PURE__ */ React.createElement(SysFileHead, { file }),
    /* @__PURE__ */ React.createElement(SysTlsRunning, { running: file.running }),
    /* @__PURE__ */ React.createElement(SysNote, { msg }),
    /* @__PURE__ */ React.createElement(SysTomlForm, { name: "console", fields: SYS_CONSOLE_TLS_FIELDS, values: file.values || {}, onSaved: reload }),
    /* @__PURE__ */ React.createElement("span", { className: "hint" }, "A browser trusts only a certificate a public authority issued for the name it opens. Put the files in place before saving: a pair that does not load is refused."),
    /* @__PURE__ */ React.createElement(SysRestartOffer, { applies: file.applies, restart: file.restart })
  );
}
const SYS_PEER_FIELDS = (slug) => [
  { table: `peers.${slug}`, key: "url", label: "url", kind: "url", hint: "the peer's chat server or console base URL" },
  { table: `peers.${slug}`, key: "send_path", label: "send_path", kind: "str", placeholder: "/api/send (/peer/send with a token)" },
  { table: `peers.${slug}`, key: "name", label: "name", kind: "str", hint: "how its messages show here" },
  { table: `peers.${slug}`, key: "sender", label: "sender", kind: "str", hint: "the name that peer knows this install by" },
  { table: `peers.${slug}`, key: "reach", label: "reach", kind: "list", hint: "local cousins it may write to, comma separated" }
];
function SysPeersEditor({ file, reload }) {
  const [msg, setMsg] = React.useState(null);
  const [slug, setSlug] = React.useState("");
  const [url, setUrl] = React.useState("");
  const add = async () => {
    const res = await sysSend("POST", "/api/system/config/peers", { changes: [
      { table: `peers.${slug}`, key: "url", value: url },
      { table: `peers.${slug}`, key: "reach", value: [] }
    ] });
    setMsg(res.ok ? { ok: true, text: `${slug} added` } : { ok: false, text: res.d.error || "refused" });
    if (res.ok) {
      setSlug("");
      setUrl("");
    }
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
  return /* @__PURE__ */ React.createElement(SysPanel, { title: "external peers", sub: "config/external-peers.toml: cousins on another install" }, /* @__PURE__ */ React.createElement(SysFileHead, { file }), /* @__PURE__ */ React.createElement(SysNote, { msg }), Object.entries(file.peers || {}).map(([s, p]) => /* @__PURE__ */ React.createElement("div", { key: s, style: { borderTop: "1px solid var(--line-soft)", paddingTop: 8 } }, /* @__PURE__ */ React.createElement("div", { style: { display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" } }, /* @__PURE__ */ React.createElement("span", { className: "eyebrow" }, s), p.shadowed && /* @__PURE__ */ React.createElement(Pill, { tone: "amber" }, "a local cousin has this slug: the local one wins"), p.unknown_reach.length > 0 && /* @__PURE__ */ React.createElement(Pill, { tone: "amber" }, "reach names no local cousin: ", p.unknown_reach.join(", ")), /* @__PURE__ */ React.createElement("span", { style: { flex: 1 } }), /* @__PURE__ */ React.createElement(SysConfirmButton, { label: "remove peer", onConfirm: () => remove(s) })), /* @__PURE__ */ React.createElement(SysTomlForm, { name: "peers", fields: SYS_PEER_FIELDS(s), values: p, onSaved: reload }), [
    ["outbound", "token", "token_file", "signs what this install sends it"],
    ["inbound", "inbound_token", "inbound_token_file", "checks what it sends to POST /peer/send"]
  ].map(([which, stKey, fileKey, what]) => /* @__PURE__ */ React.createElement("div", { key: which, className: "field" }, /* @__PURE__ */ React.createElement("label", null, which, " token (", what, ")"), /* @__PURE__ */ React.createElement(
    SecretField,
    {
      status: p[stKey] || { set: false },
      placeholder: `paste the shared ${which} secret`,
      onSubmit: (v) => token(s, which, v),
      hint: p[fileKey] ? `${fileKey} = ${p[fileKey]}` : "stored under config/peer-tokens/"
    }
  ), p[stKey] && p[stKey].error && /* @__PURE__ */ React.createElement("span", { className: "hint" }, p[stKey].error), p[fileKey] && /* @__PURE__ */ React.createElement("div", null, /* @__PURE__ */ React.createElement(SysConfirmButton, { label: `clear ${which} token`, onConfirm: () => clearToken(s, which) })))))), /* @__PURE__ */ React.createElement("div", { style: { display: "flex", gap: 8, flexWrap: "wrap", borderTop: "1px solid var(--line-soft)", paddingTop: 8 } }, /* @__PURE__ */ React.createElement("input", { className: "txt", style: { width: 140 }, value: slug, onChange: (e) => setSlug(e.target.value), placeholder: "peer slug" }), /* @__PURE__ */ React.createElement("input", { className: "txt", style: { flex: "1 1 200px" }, value: url, onChange: (e) => setUrl(e.target.value), placeholder: "http://host:port" }), /* @__PURE__ */ React.createElement("button", { className: "btn primary", style: small, disabled: !slug || !url, onClick: add }, "add peer")), /* @__PURE__ */ React.createElement(SysRestartOffer, { applies: file.applies, restart: file.restart }));
}
function SysTextFileEditor({ title, sub, file, route, reload, rows = 14, hint }) {
  const [text, setText] = React.useState(file.content);
  const [msg, setMsg] = React.useState(null);
  React.useEffect(() => setText(file.content), [file.content, file.sha]);
  const save = async () => {
    const res = await sysSend("POST", route, { content: text, base_sha: file.sha });
    setMsg(res.ok ? { ok: true, text: "saved" + (res.d.backup ? `; the old version is in ${res.d.backup}` : "") } : { ok: false, text: res.d.error || `HTTP ${res.status}` });
    if (res.ok) reload();
  };
  return /* @__PURE__ */ React.createElement(SysPanel, { title, sub }, /* @__PURE__ */ React.createElement(SysFileHead, { file }), hint && /* @__PURE__ */ React.createElement("span", { className: "hint", style: { fontSize: 11, color: "var(--fg-3)" } }, hint), /* @__PURE__ */ React.createElement("textarea", { className: "txt code", rows, value: text, onChange: (e) => setText(e.target.value), spellCheck: false }), /* @__PURE__ */ React.createElement("div", null, /* @__PURE__ */ React.createElement(SysConfirmButton, { label: "save", tone: "primary", disabled: text === file.content, onConfirm: save })), /* @__PURE__ */ React.createElement(SysNote, { msg }), /* @__PURE__ */ React.createElement(SysRestartOffer, { applies: file.applies, restart: file.restart }));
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
    if (res.ok) {
      setSaved(res.d.restart);
      reload();
    }
  };
  const small = { fontSize: 10, padding: "2px 8px", minHeight: 18 };
  const dirty = JSON.stringify(items) !== JSON.stringify(file.allow || []);
  return /* @__PURE__ */ React.createElement(SysPanel, { title: "network allowlist", sub: "config/net-allowlist.json: networks beyond loopback and the private ranges" }, /* @__PURE__ */ React.createElement(SysFileHead, { file }), /* @__PURE__ */ React.createElement("span", { className: "hint mono", style: { fontSize: 11, color: "var(--fg-3)" } }, "always allowed: ", file.builtin.join(", "), " · you are ", file.client, "; a list that would leave you out is refused"), items.map((cidr, i) => /* @__PURE__ */ React.createElement("div", { key: cidr + i, style: { display: "flex", gap: 8, alignItems: "center" } }, /* @__PURE__ */ React.createElement("span", { className: "mono", style: { flex: 1 } }, cidr), /* @__PURE__ */ React.createElement(SysConfirmButton, { label: "remove", onConfirm: () => setItems(items.filter((_, j) => j !== i)) }))), /* @__PURE__ */ React.createElement("div", { style: { display: "flex", gap: 8 } }, /* @__PURE__ */ React.createElement("input", { className: "txt", style: { width: 200 }, value: add, onChange: (e) => setAdd(e.target.value), placeholder: "100.64.0.0/10" }), /* @__PURE__ */ React.createElement("button", { className: "btn", style: small, disabled: !add.trim(), onClick: () => {
    setItems([...items, add.trim()]);
    setAdd("");
  } }, "add"), /* @__PURE__ */ React.createElement("button", { className: "btn primary", style: small, disabled: !dirty, onClick: save }, "save")), /* @__PURE__ */ React.createElement(SysNote, { msg }), /* @__PURE__ */ React.createElement(SysRestartOffer, { applies: file.applies, restart: saved || file.restart }));
}
function SysCommandsView({ commands }) {
  return /* @__PURE__ */ React.createElement(SysPanel, { title: "agent and worker commands", sub: "read-only: a command line is code execution; edit it on the host" }, Object.entries(commands).map(([name, c]) => /* @__PURE__ */ React.createElement("div", { key: name, className: "field" }, /* @__PURE__ */ React.createElement("label", null, c.path), c.exists ? /* @__PURE__ */ React.createElement("pre", { className: "mono", style: { whiteSpace: "pre-wrap", wordBreak: "break-all", margin: 0, fontSize: 11 } }, c.content) : /* @__PURE__ */ React.createElement("span", { className: "hint" }, "absent"))));
}
function SysConfigEditors() {
  const [cfg, setCfg] = React.useState(null);
  const [failed, setFailed] = React.useState(false);
  const load = React.useCallback(async () => {
    const d = await apiGet("/api/system/config");
    setFailed(!d);
    if (d) setCfg(d.files);
  }, []);
  React.useEffect(() => {
    load();
  }, [load]);
  if (!cfg) return /* @__PURE__ */ React.createElement(SysPanel, { title: "install config" }, failed ? /* @__PURE__ */ React.createElement(SysNote, { msg: { ok: false, text: "the console did not answer /api/system/config" } }) : /* @__PURE__ */ React.createElement("span", { className: "muted" }, "loading..."));
  return /* @__PURE__ */ React.createElement(React.Fragment, null, /* @__PURE__ */ React.createElement(SysMediaEditor, { file: cfg.media, reload: load }), /* @__PURE__ */ React.createElement(
    SysPlainTomlEditor,
    {
      title: "embedding",
      sub: "config/embedding.toml: the semantic leg of memory search",
      name: "embedding",
      file: cfg.embedding,
      fields: SYS_EMBEDDING_FIELDS,
      reload: load
    }
  ), /* @__PURE__ */ React.createElement(
    SysPlainTomlEditor,
    {
      title: "hive",
      sub: "config/hive.toml: the console as the hive's queen",
      name: "hive",
      file: cfg.hive,
      fields: SYS_HIVE_FIELDS,
      reload: load
    }
  ), cfg.console && /* @__PURE__ */ React.createElement(SysConsoleTlsEditor, { file: cfg.console, reload: load }), /* @__PURE__ */ React.createElement(SysPeersEditor, { file: cfg.peers, reload: load }), /* @__PURE__ */ React.createElement(SysOutboxPanel, null), /* @__PURE__ */ React.createElement(
    SysTextFileEditor,
    {
      title: "outbound filter",
      sub: "config/outbound-filter.json",
      file: cfg.outbound_filter,
      route: "/api/system/outbound-filter",
      reload: load,
      hint: '{"terms": [...], "protected": [...], "trusted_peers": [...], "surfaces": {"<surface>": {"add": [...]}}}'
    }
  ), /* @__PURE__ */ React.createElement(
    SysTextFileEditor,
    {
      title: "law",
      sub: "config/law.md: every cousin's boot packet",
      file: cfg.law,
      route: "/api/system/law",
      reload: load,
      rows: 18
    }
  ), /* @__PURE__ */ React.createElement(SysAllowlistEditor, { file: cfg.allowlist, reload: load }), /* @__PURE__ */ React.createElement(SysCommandsView, { commands: cfg.commands }));
}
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
    apiGet("/api/tool-faults?" + q).then((r) => {
      if (live) {
        setD(r);
        setRead(true);
      }
    });
    return () => {
      live = false;
    };
  }, [days, cousin, kind]);
  const kinds = d ? d.kinds : [];
  const slugs = d ? Object.keys(d.totals).sort() : [];
  return /* @__PURE__ */ React.createElement(
    SysPanel,
    {
      title: "tool faults",
      sub: "failed or odd tool calls of the sdk cousins on this host",
      right: /* @__PURE__ */ React.createElement("span", { style: { display: "flex", gap: 6 } }, /* @__PURE__ */ React.createElement("select", { className: "sel-inline", value: days, onChange: (e) => setDays(Number(e.target.value)) }, [1, 7, 30, 90].map((n) => /* @__PURE__ */ React.createElement("option", { key: n, value: n }, n, " days"))), /* @__PURE__ */ React.createElement("select", { className: "sel-inline", value: cousin, onChange: (e) => setCousin(e.target.value) }, /* @__PURE__ */ React.createElement("option", { value: "" }, "all cousins"), (d ? d.cousins : []).map((s) => /* @__PURE__ */ React.createElement("option", { key: s, value: s }, s))), /* @__PURE__ */ React.createElement("select", { className: "sel-inline", value: kind, onChange: (e) => setKind(e.target.value) }, /* @__PURE__ */ React.createElement("option", { value: "" }, "all kinds"), kinds.map((k) => /* @__PURE__ */ React.createElement("option", { key: k, value: k }, k))))
    },
    !read ? /* @__PURE__ */ React.createElement("span", { className: "muted", style: { fontSize: 12 } }, "reading") : !d ? /* @__PURE__ */ React.createElement("span", { className: "muted", style: { fontSize: 12 } }, "could not read the log") : slugs.length === 0 ? /* @__PURE__ */ React.createElement("span", { className: "muted", style: { fontSize: 12 } }, "none in the last ", days, " days") : /* @__PURE__ */ React.createElement(React.Fragment, null, /* @__PURE__ */ React.createElement("div", { className: "table-scroll" }, /* @__PURE__ */ React.createElement("table", { className: "data" }, /* @__PURE__ */ React.createElement("thead", null, /* @__PURE__ */ React.createElement("tr", null, /* @__PURE__ */ React.createElement("th", null, "cousin"), kinds.map((k) => /* @__PURE__ */ React.createElement("th", { key: k, className: "num" }, k)))), /* @__PURE__ */ React.createElement("tbody", null, slugs.map((s) => /* @__PURE__ */ React.createElement("tr", { key: s }, /* @__PURE__ */ React.createElement("td", { className: "mono" }, s), kinds.map((k) => /* @__PURE__ */ React.createElement("td", { key: k, className: "num" }, d.totals[s][k] || 0))))))), /* @__PURE__ */ React.createElement("div", { className: "table-scroll" }, /* @__PURE__ */ React.createElement("table", { className: "data" }, /* @__PURE__ */ React.createElement("thead", null, /* @__PURE__ */ React.createElement("tr", null, /* @__PURE__ */ React.createElement("th", null, "when"), /* @__PURE__ */ React.createElement("th", null, "cousin"), /* @__PURE__ */ React.createElement("th", null, "agent"), /* @__PURE__ */ React.createElement("th", null, "model"), /* @__PURE__ */ React.createElement("th", null, "kind"), /* @__PURE__ */ React.createElement("th", null, "tool"), /* @__PURE__ */ React.createElement("th", null, "call"))), /* @__PURE__ */ React.createElement("tbody", null, d.rows.map((row) => /* @__PURE__ */ React.createElement("tr", { key: row.cousin + row.id + row.ts }, /* @__PURE__ */ React.createElement("td", { className: "mono" }, row.ts), /* @__PURE__ */ React.createElement("td", { className: "mono" }, row.cousin), /* @__PURE__ */ React.createElement("td", null, row.agent), /* @__PURE__ */ React.createElement("td", { className: "mono" }, row.model), /* @__PURE__ */ React.createElement("td", null, /* @__PURE__ */ React.createElement(Pill, { tone: row.kind === "failed" ? "gray" : "amber" }, row.kind)), /* @__PURE__ */ React.createElement("td", { className: "mono" }, row.tool), /* @__PURE__ */ React.createElement("td", { style: { whiteSpace: "pre-wrap", wordBreak: "break-word" } }, row.input, row.seconds >= 60 ? ` (${row.seconds}s)` : "", row.error ? "\n" + row.error : "")))))), d.matched > d.rows.length && /* @__PURE__ */ React.createElement("span", { className: "muted", style: { fontSize: 12 } }, "newest ", d.rows.length, " of ", d.matched))
  );
}
const SYSTEM_TABS = [
  { id: "services", label: "supervisor", order: 10 },
  { id: "loops", label: "loops", order: 20 },
  { id: "schedules", label: "schedules", order: 30 },
  { id: "faults", label: "tool faults", order: 35 },
  { id: "users", label: "users", order: 50 },
  { id: "agent", label: "agent defaults", order: 60 },
  { id: "config", label: "install config", order: 70 },
  { id: "backup", label: "backup", order: 80 },
  { id: "settings", label: "settings", order: 90 }
];
const SYS_TAB_KEY = "console_system_tab";
function systemTabs() {
  const extra = window.slotEntries ? slotEntries("system.tabs") : [];
  return SYSTEM_TABS.concat(extra.map((e) => ({ id: e.id, label: e.label || e.id, order: e.order, entry: e }))).sort((a, b) => a.order === b.order ? 0 : a.order < b.order ? -1 : 1);
}
function startSystemTab() {
  const known = (t) => t && systemTabs().some((x) => x.id === t);
  const asked = new URLSearchParams(window.location.search).get("tab");
  if (known(asked)) return asked;
  try {
    const last = localStorage.getItem(SYS_TAB_KEY);
    if (known(last)) return last;
  } catch (_e) {
  }
  return "services";
}
function SystemView({ cousins, sessionUser, onOpen, loops, auth, setAuth }) {
  const [tab, setTab] = React.useState(startSystemTab);
  const pick = (t) => {
    setTab(t);
    try {
      localStorage.setItem(SYS_TAB_KEY, t);
    } catch (_e) {
    }
    const p = new URLSearchParams(window.location.search);
    p.set("tab", t);
    window.history.replaceState(window.history.state, "", window.location.pathname + "?" + p + window.location.hash);
  };
  React.useEffect(() => {
    const on = (e) => {
      if (e.detail) pick(e.detail);
    };
    window.addEventListener("fw-system-tab", on);
    return () => window.removeEventListener("fw-system-tab", on);
  }, []);
  const tabs = systemTabs();
  const slotTab = tabs.find((t) => t.id === tab && t.entry);
  const own = tab === "loops" || tab === "settings" || !!slotTab;
  return /* @__PURE__ */ React.createElement(React.Fragment, null, /* @__PURE__ */ React.createElement("div", { className: "wrap-pad system-view", style: { maxWidth: 1100, paddingBottom: own ? 0 : void 0 } }, /* @__PURE__ */ React.createElement("div", { className: "radio-row" }, tabs.map((t) => /* @__PURE__ */ React.createElement("button", { key: t.id, className: tab === t.id ? "sel" : "", onClick: () => pick(t.id) }, t.label))), tab === "services" && /* @__PURE__ */ React.createElement(SysSupervisorPanel, null), tab === "schedules" && /* @__PURE__ */ React.createElement(SchedulesPanel, { cousins }), tab === "faults" && /* @__PURE__ */ React.createElement(ToolFaultsPanel, null), tab === "users" && /* @__PURE__ */ React.createElement(SysUsersPanel, null), tab === "backup" && /* @__PURE__ */ React.createElement(React.Fragment, null, /* @__PURE__ */ React.createElement(SysBackupPanel, { cousins }), /* @__PURE__ */ React.createElement(SysStandbyPanel, { cousins }), /* @__PURE__ */ React.createElement(SysMovePanel, { cousins })), tab === "agent" && /* @__PURE__ */ React.createElement(SysAgentDefaultsPanel, null), tab === "config" && /* @__PURE__ */ React.createElement(SysConfigEditors, null)), tab === "loops" && /* @__PURE__ */ React.createElement(LoopsView, { loops: loops || [] }), tab === "settings" && /* @__PURE__ */ React.createElement(SettingsView, { auth, setAuth }), slotTab && /* @__PURE__ */ React.createElement(SlotBoundary, { label: "system/" + slotTab.id }, /* @__PURE__ */ React.createElement(SlotEntry, { entry: slotTab.entry, props: { cousins, sessionUser, onOpen } })));
}
registerView({ id: "system", label: "System", icon: I.host, order: 60, render: (props) => /* @__PURE__ */ React.createElement(SystemView, { ...props }) });
registerSlot("inspector.panels", {
  id: "schedules",
  order: 40,
  render: ({ cousin }) => cousin && !cousin.remote && cousin.type !== "remote" ? /* @__PURE__ */ React.createElement(SchedulesPanel, { slug: cousin.slug }) : null
});
Object.assign(window, { SystemView, SchedulesPanel });
