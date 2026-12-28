const NO_TEAM = "sessions";
function staffPerson(staff, slug) {
  return (staff && staff.people || []).find((p) => p.slug === slug) || { slug, team: null, grade: null, lead: false, joined: null, medals: [] };
}
function staffEntry(staff, kind, id) {
  return staff && id && (staff.catalog[kind] || []).find((e) => e.id === id) || null;
}
function staffGroups(staff, folded) {
  const f = folded || {};
  return [{ id: NO_TEAM, name: "Sessions", collapsed: !!f[NO_TEAM] }].concat(
    (staff && staff.catalog.teams || []).map((t) => ({ ...t, collapsed: !!f[t.id] }))
  );
}
function staffAssignments(staff) {
  const out = {};
  for (const p of staff && staff.people || []) if (p.team) out[p.slug] = p.team;
  return out;
}
function byRank(staff, cousins) {
  const grades = (staff && staff.catalog.grades || []).map((g) => g.id);
  const key = (c) => {
    const p = staffPerson(staff, c.slug);
    const at = grades.indexOf(p.grade);
    return [p.lead ? 0 : 1, at < 0 ? grades.length : at, (c.name || c.slug).toLowerCase()];
  };
  return cousins.slice().sort((a, b) => {
    const x = key(a), y = key(b);
    return x[0] - y[0] || x[1] - y[1] || (x[2] < y[2] ? -1 : x[2] > y[2] ? 1 : 0);
  });
}
function staffSections(staff, shown, all) {
  const teams = staff && staff.catalog.teams || [];
  const ids = new Set(teams.map((t) => t.id));
  const teamOf = (c) => {
    const t = staffPerson(staff, c.slug).team;
    return ids.has(t) ? t : null;
  };
  const out = teams.map((t) => ({ team: t, members: byRank(staff, shown.filter((c) => teamOf(c) === t.id)) })).filter((s) => s.members.length || !all.some((c) => teamOf(c) === s.team.id));
  const rest = shown.filter((c) => !teamOf(c));
  return rest.length ? out.concat([{ team: null, members: byRank(staff, rest) }]) : out;
}
function servedFor(joined, now) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(joined || "");
  if (!m) return "";
  let n = (now.getFullYear() - +m[1]) * 12 + (now.getMonth() + 1 - +m[2]) - (now.getDate() < +m[3] ? 1 : 0);
  if (n < 1) return "less than a month";
  const years = Math.floor(n / 12);
  n = n % 12;
  const say = (k, word) => k ? `${k} ${word}${k === 1 ? "" : "s"}` : "";
  return [say(years, "year"), say(n, "month")].filter(Boolean).join(" ");
}
function medalMessage(medal, motivation) {
  return `I give you the medal "${medal.name}". ${motivation.trim()}`;
}
const staffStore = { data: null, asked: 0, listeners: /* @__PURE__ */ new Set() };
async function refreshStaff() {
  const mine = ++staffStore.asked;
  const d = await apiGet("/api/staff");
  if (!d || !d.catalog || mine !== staffStore.asked) return staffStore.data;
  staffStore.data = d;
  staffStore.listeners.forEach((fn) => fn(d));
  return d;
}
window.addEventListener("fw-staff-change", refreshStaff);
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && staffStore.listeners.size) refreshStaff();
});
function useStaff() {
  const [data, setData] = React.useState(staffStore.data);
  React.useEffect(() => {
    staffStore.listeners.add(setData);
    if (staffStore.data) setData(staffStore.data);
    else refreshStaff();
    return () => {
      staffStore.listeners.delete(setData);
    };
  }, []);
  return data;
}
async function staffWrite(method, path, body) {
  try {
    const { r, d } = await apiSend(method, "/api/staff/" + path, body);
    if (!r.ok || !d.ok) return d.error || `HTTP ${r.status}`;
    await refreshStaff();
    return "";
  } catch (e) {
    return String(e.message || e);
  }
}
const STAR = "M8 1.6l1.9 4 4.4.6-3.2 3 .8 4.4L8 11.5l-3.9 2.1.8-4.4-3.2-3 4.4-.6z";
const SIGN_ART = {
  "star": /* @__PURE__ */ React.createElement("path", { d: STAR }),
  "stars-2": /* @__PURE__ */ React.createElement(React.Fragment, null, /* @__PURE__ */ React.createElement("path", { d: STAR, transform: "translate(-.4 4.2) scale(.52)" }), /* @__PURE__ */ React.createElement("path", { d: STAR, transform: "translate(8 4.2) scale(.52)" })),
  "eagle": /* @__PURE__ */ React.createElement("path", { d: "M8 4.1c.3-1.3 1.6-1.6 2.3-.8l-1 .5c.1.6-.1 1.1-.4 1.5C10.600 5 13.200 3.900 15.400 3.200c-.2 1.300-.8 2.200-1.600 2.900.3 0 .5 0 .8-.1-.5 1.100-1.300 1.800-2.300 2.300l.5.2c-.9.900-2 1.200-3.100 1.200l1 3-1.500-.8L8 13.800l-1.200-1.900-1.500.8 1-3c-1.100 0-2.200-.3-3.100-1.200l.5-.2C2.700 7.800 1.900 7.100 1.400 6c.3.1.5.1.8.1C1.400 5.400.8 4.500.6 3.200 2.800 3.900 5.400 5 7.100 5.300 7.700 5.200 7.900 4.700 8 4.100z" }),
  "leaf": /* @__PURE__ */ React.createElement("path", { d: "M8 1.500c3.200 2 4.600 4.500 4.200 7.300-.3 2.100-1.700 3.500-3.600 3.800v2H7.400v-2c-1.900-.3-3.300-1.700-3.600-3.800C3.400 6 4.800 3.500 8 1.500z" }),
  "bars-2": /* @__PURE__ */ React.createElement(React.Fragment, null, /* @__PURE__ */ React.createElement("rect", { x: "3.400", y: "2", width: "3.400", height: "12", rx: ".6" }), /* @__PURE__ */ React.createElement("rect", { x: "9.200", y: "2", width: "3.400", height: "12", rx: ".6" })),
  "bar": /* @__PURE__ */ React.createElement("rect", { x: "6.300", y: "2", width: "3.400", height: "12", rx: ".6" }),
  "stripes-3": /* @__PURE__ */ React.createElement("path", { d: "M2 6l6-4 6 4v2.300l-6-4-6 4zM2 10l6-4 6 4v2.300l-6-4-6 4zM2 14l6-4 6 4v1.500l-6-4-6 4z" }),
  "stripes-2": /* @__PURE__ */ React.createElement("path", { d: "M2 8l6-4 6 4v2.300l-6-4-6 4zM2 12l6-4 6 4v2.300l-6-4-6 4z" }),
  "stripe": /* @__PURE__ */ React.createElement("path", { d: "M2 10l6-4 6 4v2.300l-6-4-6 4z" }),
  "dot": /* @__PURE__ */ React.createElement("circle", { cx: "8", cy: "8", r: "3" })
};
function GradeSign({ grade, size = 13 }) {
  if (!grade) return null;
  return /* @__PURE__ */ React.createElement("span", { className: "grade-sign", title: grade.name }, /* @__PURE__ */ React.createElement("svg", { viewBox: "0 0 16 16", width: size, height: size, fill: "currentColor", role: "img", "aria-label": grade.name }, SIGN_ART[grade.sign] || SIGN_ART.dot));
}
function StaffPicture({ entry, kind, size, title }) {
  if (!entry) return null;
  const label = title || entry.name;
  if (entry.picture) {
    return /* @__PURE__ */ React.createElement(
      "img",
      {
        className: "staff-picture " + kind,
        src: `/api/staff/pictures/${entry.picture}`,
        width: size,
        height: size,
        alt: entry.name,
        title: label
      }
    );
  }
  if (kind === "team") {
    return /* @__PURE__ */ React.createElement("span", { className: "staff-letter", title: label, style: { width: size, height: size, fontSize: size * 0.45 } }, entry.name.slice(0, 1).toUpperCase());
  }
  return /* @__PURE__ */ React.createElement("svg", { className: "staff-picture medal", viewBox: "0 0 32 32", width: size, height: size, role: "img", "aria-label": entry.name }, /* @__PURE__ */ React.createElement("title", null, label), /* @__PURE__ */ React.createElement("path", { d: "M10 2h5l1 9h-4zM22 2h-5l-1 9h4z", fill: "var(--accent)" }), /* @__PURE__ */ React.createElement("circle", { cx: "16", cy: "20", r: "9.500", fill: "var(--amber)" }), /* @__PURE__ */ React.createElement("path", { d: STAR, transform: "translate(8.800 12.700) scale(.9)", fill: "var(--bg-1)" }));
}
function MedalRow({ staff, slug, size = 26 }) {
  const medals = staffPerson(staff, slug).medals;
  if (!medals.length) return null;
  return /* @__PURE__ */ React.createElement("span", { className: "medal-row" }, medals.map((a) => {
    const medal = staffEntry(staff, "medals", a.medal);
    return medal && /* @__PURE__ */ React.createElement(
      StaffPicture,
      {
        key: a.id,
        entry: medal,
        kind: "medal",
        size,
        title: `${medal.name}, ${(a.awarded_at || "").slice(0, 10)}: ${a.motivation}`
      }
    );
  }));
}
function StaffError({ text }) {
  return text ? /* @__PURE__ */ React.createElement("div", { className: "staff-error", role: "alert" }, text) : null;
}
function StaffModal({ title, onClose, children, foot, width }) {
  React.useEffect(() => {
    const onKey = (e) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return /* @__PURE__ */ React.createElement("div", { className: "modal-bg", onClick: onClose }, /* @__PURE__ */ React.createElement("div", { className: "modal", role: "dialog", "aria-label": title, onClick: (e) => e.stopPropagation(), style: { width: width || 580, maxWidth: "96vw" } }, /* @__PURE__ */ React.createElement("div", { className: "hdr" }, /* @__PURE__ */ React.createElement("span", null, title), /* @__PURE__ */ React.createElement("span", { style: { flex: 1 } }), /* @__PURE__ */ React.createElement("button", { className: "close", onClick: onClose, "aria-label": "close" }, "×")), /* @__PURE__ */ React.createElement("div", { className: "body" }, children), foot && /* @__PURE__ */ React.createElement("div", { className: "foot" }, foot)));
}
function AwardModal({ staff, cousin, nomination, onClose, sessionUser }) {
  const [medal, setMedal] = React.useState(nomination ? nomination.medal : "");
  const [why, setWhy] = React.useState(nomination ? nomination.reason : "");
  const [tell, setTell] = React.useState(!cousin.remote);
  const [busy, setBusy] = React.useState(false);
  const [err, setErr] = React.useState("");
  const picked = staffEntry(staff, "medals", medal);
  const user = cousin.operator || sessionUser || "";
  const give = async () => {
    setBusy(true);
    setErr("");
    const refused = await staffWrite("POST", "awards", {
      cousin: cousin.slug,
      medal,
      motivation: why,
      ...nomination ? { nomination: nomination.id } : {}
    });
    if (refused) {
      setErr(refused);
      setBusy(false);
      return;
    }
    if (tell && user) {
      try {
        const { r, d } = await apiSend(
          "POST",
          "/api/chat/send",
          { cousin: cousin.slug, user, message: medalMessage(picked, why) }
        );
        if (!r.ok) throw new Error(d && d.error || `HTTP ${r.status}`);
      } catch (e) {
        setErr(`The medal is given, but the message did not go: ${e.message || e}`);
        setBusy(false);
        setMedal("");
        return;
      }
    }
    onClose();
  };
  return /* @__PURE__ */ React.createElement(StaffModal, { title: `a medal for ${cousin.name || cousin.slug}`, onClose, foot: /* @__PURE__ */ React.createElement(React.Fragment, null, /* @__PURE__ */ React.createElement("button", { className: "btn", onClick: onClose }, "cancel"), /* @__PURE__ */ React.createElement("button", { className: "btn primary", "data-award": true, disabled: busy || !picked || !why.trim(), onClick: give }, busy ? "giving..." : "give the medal")) }, /* @__PURE__ */ React.createElement("div", { className: "medal-grid" }, staff.catalog.medals.map((m) => /* @__PURE__ */ React.createElement(
    "button",
    {
      key: m.id,
      className: "medal-pick" + (m.id === medal ? " sel" : ""),
      "aria-pressed": m.id === medal,
      onClick: () => setMedal(m.id),
      title: m.meaning
    },
    /* @__PURE__ */ React.createElement(StaffPicture, { entry: m, kind: "medal", size: 72 }),
    /* @__PURE__ */ React.createElement("span", null, m.name)
  )), !staff.catalog.medals.length && /* @__PURE__ */ React.createElement("span", { className: "muted" }, 'There are no medals yet: add one on the Staff page, under "teams, grades, medals".')), picked && picked.meaning && /* @__PURE__ */ React.createElement("div", { className: "muted", style: { marginTop: 8 } }, picked.meaning), /* @__PURE__ */ React.createElement("label", { className: "staff-label" }, "motivation", /* @__PURE__ */ React.createElement(
    "textarea",
    {
      className: "txt",
      value: why,
      maxLength: 1e3,
      onChange: (e) => setWhy(e.target.value),
      placeholder: "what it did to earn this",
      style: { minHeight: 90 }
    }
  )), !cousin.remote && user && /* @__PURE__ */ React.createElement("label", { className: "staff-check" }, /* @__PURE__ */ React.createElement("input", { type: "checkbox", checked: tell, onChange: (e) => setTell(e.target.checked) }), "tell ", cousin.name || cousin.slug, " in the chat"), /* @__PURE__ */ React.createElement(StaffError, { text: err }));
}
function StaffPanel({ cousin }) {
  const staff = useStaff();
  const [err, setErr] = React.useState("");
  const [giving, setGiving] = React.useState(false);
  React.useEffect(() => {
    setErr("");
    setGiving(false);
  }, [cousin.slug]);
  if (!staff) return null;
  const me = staffPerson(staff, cousin.slug);
  const team = staffEntry(staff, "teams", me.team);
  const save = async (changes) => setErr(await staffWrite("POST", `people/${cousin.slug}`, changes));
  const takeBack = async (a) => {
    const medal = staffEntry(staff, "medals", a.medal);
    if (window.confirm(`Take back "${medal ? medal.name : a.medal}" from ${cousin.name || cousin.slug}?`))
      setErr(await staffWrite("DELETE", `awards/${a.id}`));
  };
  const locked = staff.writable ? void 0 : "log in as a console user to change this";
  return /* @__PURE__ */ React.createElement("div", { "data-staff-panel": true }, /* @__PURE__ */ React.createElement(SectionLabel, null, "staff"), /* @__PURE__ */ React.createElement("dl", { className: "kv" }, /* @__PURE__ */ React.createElement("dt", null, "team"), /* @__PURE__ */ React.createElement("dd", null, /* @__PURE__ */ React.createElement("select", { className: "sel", "aria-label": "team", value: me.team || "", onChange: (e) => save({ team: e.target.value || null }) }, /* @__PURE__ */ React.createElement("option", { value: "" }, "no team"), staff.catalog.teams.map((t) => /* @__PURE__ */ React.createElement("option", { key: t.id, value: t.id }, t.name, t.department ? ` (${t.department})` : "")))), team && /* @__PURE__ */ React.createElement(React.Fragment, null, /* @__PURE__ */ React.createElement("dt", null, "leads it"), /* @__PURE__ */ React.createElement("dd", null, /* @__PURE__ */ React.createElement("input", { type: "checkbox", "aria-label": "leads the team", checked: me.lead, onChange: (e) => save({ lead: e.target.checked }) }))), /* @__PURE__ */ React.createElement("dt", null, "grade"), /* @__PURE__ */ React.createElement("dd", { style: { display: "flex", alignItems: "center", gap: 8 } }, /* @__PURE__ */ React.createElement(
    "select",
    {
      className: "sel",
      "aria-label": "grade",
      value: me.grade || "",
      disabled: !staff.writable,
      title: locked,
      onChange: (e) => save({ grade: e.target.value || null })
    },
    /* @__PURE__ */ React.createElement("option", { value: "" }, "no grade"),
    staff.catalog.grades.map((g) => /* @__PURE__ */ React.createElement("option", { key: g.id, value: g.id }, g.name))
  ), " ", /* @__PURE__ */ React.createElement(GradeSign, { grade: staffEntry(staff, "grades", me.grade), size: 16 })), /* @__PURE__ */ React.createElement("dt", null, "since"), /* @__PURE__ */ React.createElement("dd", null, /* @__PURE__ */ React.createElement(
    "input",
    {
      type: "date",
      className: "txt",
      "aria-label": "with us since",
      value: me.joined || "",
      disabled: !staff.writable,
      title: locked,
      style: { width: 150 },
      onChange: (e) => save({ joined: e.target.value || null })
    }
  ), me.joined && /* @__PURE__ */ React.createElement("span", { className: "muted" }, " ", servedFor(me.joined, /* @__PURE__ */ new Date())))), me.medals.map((a) => {
    const medal = staffEntry(staff, "medals", a.medal) || { name: a.medal };
    return /* @__PURE__ */ React.createElement("div", { key: a.id, className: "medal-line" }, /* @__PURE__ */ React.createElement(StaffPicture, { entry: medal, kind: "medal", size: 44 }), /* @__PURE__ */ React.createElement("div", null, /* @__PURE__ */ React.createElement("b", null, medal.name), " ", /* @__PURE__ */ React.createElement("span", { className: "muted" }, (a.awarded_at || "").slice(0, 10), ", from ", a.awarded_by), /* @__PURE__ */ React.createElement("div", null, a.motivation)), staff.writable && /* @__PURE__ */ React.createElement("button", { className: "btn ghost", onClick: () => takeBack(a) }, "take back"));
  }), /* @__PURE__ */ React.createElement("button", { className: "btn", "data-give-medal": true, disabled: !staff.writable, title: locked, onClick: () => setGiving(true), style: { margin: "8px 0 4px" } }, "give a medal"), /* @__PURE__ */ React.createElement(StaffError, { text: err }), giving && /* @__PURE__ */ React.createElement(AwardModal, { staff, cousin, onClose: () => setGiving(false) }));
}
function StaffNominations({ staff, cousins }) {
  const [giving, setGiving] = React.useState(null);
  const [err, setErr] = React.useState("");
  if (!staff || !((staff.nominations || []).length || giving || err)) return null;
  const who = (slug) => cousins.find((c) => c.slug === slug) || { slug, name: slug };
  return /* @__PURE__ */ React.createElement("div", { className: "staff-nominations", "data-nominations": true }, staff.nominations.map((n) => {
    const medal = staffEntry(staff, "medals", n.medal) || { name: n.medal };
    return /* @__PURE__ */ React.createElement("div", { key: n.id, className: "medal-line" }, /* @__PURE__ */ React.createElement(StaffPicture, { entry: medal, kind: "medal", size: 44 }), /* @__PURE__ */ React.createElement("div", null, /* @__PURE__ */ React.createElement("b", null, who(n.nominated_by).name), " nominates ", /* @__PURE__ */ React.createElement("b", null, who(n.cousin).name), " for ", /* @__PURE__ */ React.createElement("b", null, medal.name), /* @__PURE__ */ React.createElement("div", null, n.reason), n.proof && /* @__PURE__ */ React.createElement("div", { className: "muted" }, "proof: ", n.proof)), staff.writable && /* @__PURE__ */ React.createElement("span", { style: { display: "flex", gap: 6 } }, /* @__PURE__ */ React.createElement("button", { className: "btn primary", onClick: () => setGiving(n) }, "give it"), /* @__PURE__ */ React.createElement("button", { className: "btn", onClick: async () => setErr(await staffWrite("POST", `nominations/${n.id}/decline`)) }, "decline")));
  }), /* @__PURE__ */ React.createElement(StaffError, { text: err }), giving && /* @__PURE__ */ React.createElement(AwardModal, { staff, cousin: who(giving.cousin), nomination: giving, onClose: () => setGiving(null) }));
}
function pictureData(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",")[1] || "");
    reader.onerror = () => reject(new Error("the file could not be read"));
    reader.readAsDataURL(file);
  });
}
const STAFF_LISTS = [
  { kind: "team", key: "teams", label: "teams", fields: ["name", "department"] },
  { kind: "grade", key: "grades", label: "grades", fields: ["name", "meaning"] },
  { kind: "medal", key: "medals", label: "medals", fields: ["name", "meaning"] }
];
function StaffEntryRow({ staff, list, entry, onMove, first, last, onError }) {
  const [draft, setDraft] = React.useState(entry);
  React.useEffect(() => {
    setDraft(entry);
  }, [entry.name, entry.department, entry.meaning, entry.sign]);
  const open = list.kind === "team" || staff.writable;
  const path = `catalog/${list.kind}/${encodeURIComponent(entry.id)}`;
  const save = async (changes) => onError(await staffWrite("POST", path, changes));
  const upload = async (file) => {
    if (!file) return;
    try {
      onError(await staffWrite("POST", path + "/picture", { data: await pictureData(file) }));
    } catch (e) {
      onError(String(e.message || e));
    }
  };
  const remove = async () => {
    if (window.confirm(`Remove the ${list.kind} "${entry.name}"?` + (list.kind === "team" ? " Its cousins are on no team then." : "")))
      onError(await staffWrite("DELETE", path));
  };
  return /* @__PURE__ */ React.createElement("div", { className: "staff-entry", "data-entry": entry.id }, list.kind === "grade" ? /* @__PURE__ */ React.createElement(GradeSign, { grade: entry, size: 20 }) : /* @__PURE__ */ React.createElement("label", { className: "staff-upload", title: staff.writable ? "choose a picture (PNG, JPEG or WebP)" : "log in to change the picture" }, /* @__PURE__ */ React.createElement(StaffPicture, { entry, kind: list.kind, size: 40 }), /* @__PURE__ */ React.createElement(
    "input",
    {
      type: "file",
      accept: "image/png,image/jpeg,image/webp",
      disabled: !staff.writable,
      "aria-label": `picture of ${entry.name}`,
      onChange: (e) => {
        upload(e.target.files[0]);
        e.target.value = "";
      }
    }
  )), list.fields.map((f) => /* @__PURE__ */ React.createElement(
    "input",
    {
      key: f,
      className: "txt",
      "aria-label": `${f} of ${entry.name}`,
      placeholder: f,
      value: draft[f] || "",
      disabled: !open,
      onChange: (e) => setDraft({ ...draft, [f]: e.target.value }),
      onKeyDown: (e) => {
        if (e.key === "Enter") e.target.blur();
      },
      onBlur: () => {
        if ((draft[f] || "") !== (entry[f] || "")) save({ [f]: draft[f] || "" });
      }
    }
  )), list.kind === "grade" && /* @__PURE__ */ React.createElement(
    "select",
    {
      className: "sel",
      "aria-label": `sign of ${entry.name}`,
      value: entry.sign || "",
      disabled: !open,
      onChange: (e) => save({ sign: e.target.value || null })
    },
    /* @__PURE__ */ React.createElement("option", { value: "" }, "no sign"),
    (staff.signs || []).map((s) => /* @__PURE__ */ React.createElement("option", { key: s, value: s }, s))
  ), /* @__PURE__ */ React.createElement("button", { className: "btn ghost", disabled: !open || first, onClick: () => onMove(-1), "aria-label": `move ${entry.name} up` }, "↑"), /* @__PURE__ */ React.createElement("button", { className: "btn ghost", disabled: !open || last, onClick: () => onMove(1), "aria-label": `move ${entry.name} down` }, "↓"), /* @__PURE__ */ React.createElement("button", { className: "btn ghost", disabled: !open, onClick: remove }, "remove"));
}
function StaffListsModal({ staff, onClose }) {
  const [tab, setTab] = React.useState("team");
  const [name, setName] = React.useState("");
  const [err, setErr] = React.useState("");
  const list = STAFF_LISTS.find((l) => l.kind === tab);
  const rows = staff.catalog[list.key];
  const open = tab === "team" || staff.writable;
  const add = async () => {
    const refused = await staffWrite("POST", `catalog/${tab}`, { name });
    setErr(refused);
    if (!refused) setName("");
  };
  const move = async (at, by) => {
    const ids = rows.map((r) => r.id);
    const [moved] = ids.splice(at, 1);
    ids.splice(at + by, 0, moved);
    setErr(await staffWrite("POST", `order/${tab}`, { ids }));
  };
  return /* @__PURE__ */ React.createElement(StaffModal, { title: "teams, grades and medals", onClose, width: 860 }, /* @__PURE__ */ React.createElement("div", { className: "radio-row" }, STAFF_LISTS.map((l) => /* @__PURE__ */ React.createElement("button", { key: l.kind, className: tab === l.kind ? "sel" : "", onClick: () => {
    setTab(l.kind);
    setErr("");
  } }, l.label))), !open && /* @__PURE__ */ React.createElement("div", { className: "muted", style: { margin: "8px 0" } }, "Log in as a console user to change the ", list.label, "."), rows.map((entry, i) => /* @__PURE__ */ React.createElement(
    StaffEntryRow,
    {
      key: entry.id,
      staff,
      list,
      entry,
      first: i === 0,
      last: i === rows.length - 1,
      onMove: (by) => move(i, by),
      onError: setErr
    }
  )), /* @__PURE__ */ React.createElement("div", { className: "staff-entry" }, /* @__PURE__ */ React.createElement(
    "input",
    {
      className: "txt",
      value: name,
      disabled: !open,
      placeholder: `a new ${tab}'s name`,
      "aria-label": `new ${tab}`,
      onChange: (e) => setName(e.target.value),
      onKeyDown: (e) => {
        if (e.key === "Enter" && name.trim()) add();
      }
    }
  ), /* @__PURE__ */ React.createElement("button", { className: "btn primary", disabled: !open || !name.trim(), onClick: add }, I.plus, " add")), /* @__PURE__ */ React.createElement(StaffError, { text: err }));
}
function StaffFormer({ staff }) {
  const [open, setOpen] = React.useState(false);
  const former = staff && staff.former || [];
  if (!former.length) return null;
  return /* @__PURE__ */ React.createElement("div", { style: { marginTop: 26 } }, /* @__PURE__ */ React.createElement("button", { className: "btn ghost", "aria-expanded": open, onClick: () => setOpen((v) => !v) }, open ? "▾" : "▸", " ", former.length, " who left"), open && former.map((p) => /* @__PURE__ */ React.createElement("div", { key: p.slug, className: "staff-former" }, /* @__PURE__ */ React.createElement(GradeSign, { grade: staffEntry(staff, "grades", p.grade) }), " ", /* @__PURE__ */ React.createElement("span", null, p.slug), /* @__PURE__ */ React.createElement("span", { className: "muted" }, p.left || ""), " ", /* @__PURE__ */ React.createElement(MedalRow, { staff: { ...staff, people: former }, slug: p.slug, size: 22 }))));
}
Object.assign(window, {
  NO_TEAM,
  staffPerson,
  staffEntry,
  staffGroups,
  staffAssignments,
  staffSections,
  byRank,
  useStaff,
  refreshStaff,
  staffWrite,
  GradeSign,
  StaffPicture,
  MedalRow,
  StaffPanel,
  StaffNominations,
  StaffListsModal,
  StaffFormer
});
