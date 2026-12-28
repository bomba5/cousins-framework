// The staff register on the page (docs/staff.md): the teams that group the
// sidebar and the Staff page, grades and their signs, medals. One read of
// GET /api/staff serves every place that shows a part of it.

// ---- staff helpers
const NO_TEAM = "sessions";

// The register's row of a cousin; an empty one before the first answer.
function staffPerson(staff, slug) {
  return ((staff && staff.people) || []).find(p => p.slug === slug)
    || { slug, team: null, grade: null, lead: false, joined: null, medals: [] };
}

function staffEntry(staff, kind, id) {
  return (staff && id && (staff.catalog[kind] || []).find(e => e.id === id)) || null;
}

// The sidebar's groups: the cousins with no team first, then the teams in
// their order. What is folded is this user's own (`folded`: {id: true}).
function staffGroups(staff, folded) {
  const f = folded || {};
  return [{ id: NO_TEAM, name: "Sessions", collapsed: !!f[NO_TEAM] }].concat(
    ((staff && staff.catalog.teams) || []).map(t => ({ ...t, collapsed: !!f[t.id] })));
}

function staffAssignments(staff) {
  const out = {};
  for (const p of (staff && staff.people) || []) if (p.team) out[p.slug] = p.team;
  return out;
}

// A team's members in the order they are shown: who leads, then by grade
// (the list's order), then by name.
function byRank(staff, cousins) {
  const grades = ((staff && staff.catalog.grades) || []).map(g => g.id);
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

// The Staff page's sections: every team with its shown members, then the
// cousins with none. `shown` are the cousins on the page, `all` includes
// the hidden ones: a team whose members are all hidden is left out, a
// team nobody is on is not.
function staffSections(staff, shown, all) {
  const teams = (staff && staff.catalog.teams) || [];
  const ids = new Set(teams.map(t => t.id));
  const teamOf = (c) => { const t = staffPerson(staff, c.slug).team; return ids.has(t) ? t : null; };
  const out = teams.map(t => ({ team: t, members: byRank(staff, shown.filter(c => teamOf(c) === t.id)) }))
    .filter(s => s.members.length || !all.some(c => teamOf(c) === s.team.id));
  const rest = shown.filter(c => !teamOf(c));
  return rest.length ? out.concat([{ team: null, members: byRank(staff, rest) }]) : out;
}

// "3 months", "1 year 2 months", from an ISO day; "" when unknown.
function servedFor(joined, now) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(joined || "");
  if (!m) return "";
  let n = (now.getFullYear() - +m[1]) * 12 + (now.getMonth() + 1 - +m[2]) - (now.getDate() < +m[3] ? 1 : 0);
  if (n < 1) return "less than a month";
  const years = Math.floor(n / 12); n = n % 12;
  const say = (k, word) => k ? `${k} ${word}${k === 1 ? "" : "s"}` : "";
  return [say(years, "year"), say(n, "month")].filter(Boolean).join(" ");
}

function medalMessage(medal, motivation) {
  return `I give you the medal "${medal.name}". ${motivation.trim()}`;
}
// ---- end staff helpers

// One copy of the register for the whole page. It is read on the first use,
// after a staff-change event, and when the page comes back to the front.
const staffStore = { data: null, asked: 0, listeners: new Set() };
async function refreshStaff() {
  const mine = ++staffStore.asked;
  const d = await apiGet("/api/staff");
  if (!d || !d.catalog || mine !== staffStore.asked) return staffStore.data;
  staffStore.data = d;
  staffStore.listeners.forEach(fn => fn(d));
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
    if (staffStore.data) setData(staffStore.data); else refreshStaff();
    return () => { staffStore.listeners.delete(setData); };
  }, []);
  return data;
}

// A write to the register: "" when it took, else the reason. The register
// is read again before it answers, so the caller sees the result.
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

// ---- drawn signs
const STAR = "M8 1.6l1.9 4 4.4.6-3.2 3 .8 4.4L8 11.5l-3.9 2.1.8-4.4-3.2-3 4.4-.6z";
const SIGN_ART = {
  "star": <path d={STAR} />,
  "stars-2": <><path d={STAR} transform="translate(-.4 4.2) scale(.52)" /><path d={STAR} transform="translate(8 4.2) scale(.52)" /></>,
  "eagle": <path d="M8 4.1c.3-1.3 1.6-1.6 2.3-.8l-1 .5c.1.6-.1 1.1-.4 1.5C10.600 5 13.200 3.900 15.400 3.200c-.2 1.300-.8 2.200-1.600 2.900.3 0 .5 0 .8-.1-.5 1.100-1.300 1.800-2.300 2.300l.5.2c-.9.900-2 1.200-3.100 1.200l1 3-1.500-.8L8 13.800l-1.200-1.900-1.500.8 1-3c-1.100 0-2.200-.3-3.100-1.200l.5-.2C2.700 7.800 1.900 7.100 1.400 6c.3.1.5.1.8.1C1.400 5.400.8 4.500.6 3.200 2.800 3.900 5.400 5 7.100 5.300 7.700 5.200 7.900 4.700 8 4.100z" />,
  "leaf": <path d="M8 1.500c3.200 2 4.600 4.500 4.200 7.300-.3 2.100-1.700 3.500-3.600 3.800v2H7.400v-2c-1.900-.3-3.300-1.700-3.600-3.800C3.400 6 4.800 3.500 8 1.500z" />,
  "bars-2": <><rect x="3.400" y="2" width="3.400" height="12" rx=".6" /><rect x="9.200" y="2" width="3.400" height="12" rx=".6" /></>,
  "bar": <rect x="6.300" y="2" width="3.400" height="12" rx=".6" />,
  "stripes-3": <path d="M2 6l6-4 6 4v2.300l-6-4-6 4zM2 10l6-4 6 4v2.300l-6-4-6 4zM2 14l6-4 6 4v1.500l-6-4-6 4z" />,
  "stripes-2": <path d="M2 8l6-4 6 4v2.300l-6-4-6 4zM2 12l6-4 6 4v2.300l-6-4-6 4z" />,
  "stripe": <path d="M2 10l6-4 6 4v2.300l-6-4-6 4z" />,
  "dot": <circle cx="8" cy="8" r="3" />,
};

function GradeSign({ grade, size = 13 }) {
  if (!grade) return null;
  return (
    <span className="grade-sign" title={grade.name}>
      <svg viewBox="0 0 16 16" width={size} height={size} fill="currentColor" role="img" aria-label={grade.name}>
        {SIGN_ART[grade.sign] || SIGN_ART.dot}
      </svg>
    </span>
  );
}

// A team's patch or a medal: its picture, or a drawn one until it has one.
function StaffPicture({ entry, kind, size, title }) {
  if (!entry) return null;
  const label = title || entry.name;
  if (entry.picture) {
    return <img className={"staff-picture " + kind} src={`/api/staff/pictures/${entry.picture}`}
                width={size} height={size} alt={entry.name} title={label} />;
  }
  if (kind === "team") {
    return <span className="staff-letter" title={label} style={{ width: size, height: size, fontSize: size * 0.45 }}>
      {entry.name.slice(0, 1).toUpperCase()}</span>;
  }
  return (
    <svg className="staff-picture medal" viewBox="0 0 32 32" width={size} height={size} role="img" aria-label={entry.name}>
      <title>{label}</title>
      <path d="M10 2h5l1 9h-4zM22 2h-5l-1 9h4z" fill="var(--accent)" />
      <circle cx="16" cy="20" r="9.500" fill="var(--amber)" />
      <path d={STAR} transform="translate(8.800 12.700) scale(.9)" fill="var(--bg-1)" />
    </svg>
  );
}

// A cousin's medals in a row; each says what it is for and why it was given.
function MedalRow({ staff, slug, size = 26 }) {
  const medals = staffPerson(staff, slug).medals;
  if (!medals.length) return null;
  return (
    <span className="medal-row">
      {medals.map(a => {
        const medal = staffEntry(staff, "medals", a.medal);
        return medal && <StaffPicture key={a.id} entry={medal} kind="medal" size={size}
          title={`${medal.name}, ${(a.awarded_at || "").slice(0, 10)}: ${a.motivation}`} />;
      })}
    </span>
  );
}

function StaffError({ text }) {
  return text ? <div className="staff-error" role="alert">{text}</div> : null;
}

function StaffModal({ title, onClose, children, foot, width }) {
  React.useEffect(() => {
    const onKey = (e) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="modal-bg" onClick={onClose}>
      <div className="modal" role="dialog" aria-label={title} onClick={e => e.stopPropagation()} style={{ width: width || 580, maxWidth: "96vw" }}>
        <div className="hdr"><span>{title}</span><span style={{ flex: 1 }} />
          <button className="close" onClick={onClose} aria-label="close">×</button></div>
        <div className="body">{children}</div>
        {foot && <div className="foot">{foot}</div>}
      </div>
    </div>
  );
}

// Give a medal: which one, why, and whether the cousin hears it in its chat.
function AwardModal({ staff, cousin, nomination, onClose, sessionUser }) {
  const [medal, setMedal] = React.useState(nomination ? nomination.medal : "");
  const [why, setWhy] = React.useState(nomination ? nomination.reason : "");
  const [tell, setTell] = React.useState(!cousin.remote);
  const [busy, setBusy] = React.useState(false);
  const [err, setErr] = React.useState("");
  const picked = staffEntry(staff, "medals", medal);
  const user = cousin.operator || sessionUser || "";
  const give = async () => {
    setBusy(true); setErr("");
    const refused = await staffWrite("POST", "awards", { cousin: cousin.slug, medal, motivation: why,
      ...(nomination ? { nomination: nomination.id } : {}) });
    if (refused) { setErr(refused); setBusy(false); return; }
    if (tell && user) {
      try {
        const { r, d } = await apiSend("POST", "/api/chat/send",
          { cousin: cousin.slug, user, message: medalMessage(picked, why) });
        if (!r.ok) throw new Error((d && d.error) || `HTTP ${r.status}`);
      } catch (e) {
        // the medal is given: only the message is missing
        setErr(`The medal is given, but the message did not go: ${e.message || e}`);
        setBusy(false); setMedal("");
        return;
      }
    }
    onClose();
  };
  return (
    <StaffModal title={`a medal for ${cousin.name || cousin.slug}`} onClose={onClose} foot={<>
      <button className="btn" onClick={onClose}>cancel</button>
      <button className="btn primary" data-award disabled={busy || !picked || !why.trim()} onClick={give}>
        {busy ? "giving..." : "give the medal"}</button></>}>
      <div className="medal-grid">
        {staff.catalog.medals.map(m => (
          <button key={m.id} className={"medal-pick" + (m.id === medal ? " sel" : "")} aria-pressed={m.id === medal}
                  onClick={() => setMedal(m.id)} title={m.meaning}>
            <StaffPicture entry={m} kind="medal" size={72} /><span>{m.name}</span>
          </button>
        ))}
        {!staff.catalog.medals.length && <span className="muted">There are no medals yet: add one on the Staff page, under "teams, grades, medals".</span>}
      </div>
      {picked && picked.meaning && <div className="muted" style={{ marginTop: 8 }}>{picked.meaning}</div>}
      <label className="staff-label">motivation
        <textarea className="txt" value={why} maxLength={1000} onChange={e => setWhy(e.target.value)}
                  placeholder="what it did to earn this" style={{ minHeight: 90 }} /></label>
      {!cousin.remote && user && <label className="staff-check">
        <input type="checkbox" checked={tell} onChange={e => setTell(e.target.checked)} />
        tell {cousin.name || cousin.slug} in the chat</label>}
      <StaffError text={err} />
    </StaffModal>
  );
}

// A cousin's part of the register, in the inspector.
function StaffPanel({ cousin }) {
  const staff = useStaff();
  const [err, setErr] = React.useState("");
  const [giving, setGiving] = React.useState(false);
  React.useEffect(() => { setErr(""); setGiving(false); }, [cousin.slug]);
  if (!staff) return null;
  const me = staffPerson(staff, cousin.slug);
  const team = staffEntry(staff, "teams", me.team);
  const save = async (changes) => setErr(await staffWrite("POST", `people/${cousin.slug}`, changes));
  const takeBack = async (a) => {
    const medal = staffEntry(staff, "medals", a.medal);
    if (window.confirm(`Take back "${medal ? medal.name : a.medal}" from ${cousin.name || cousin.slug}?`))
      setErr(await staffWrite("DELETE", `awards/${a.id}`));
  };
  const locked = staff.writable ? undefined : "log in as a console user to change this";
  return (
    <div data-staff-panel>
      <SectionLabel>staff</SectionLabel>
      <dl className="kv">
        <dt>team</dt><dd><select className="sel" aria-label="team" value={me.team || ""} onChange={e => save({ team: e.target.value || null })}>
          <option value="">no team</option>
          {staff.catalog.teams.map(t => <option key={t.id} value={t.id}>{t.name}{t.department ? ` (${t.department})` : ""}</option>)}
        </select></dd>
        {team && <><dt>leads it</dt><dd><input type="checkbox" aria-label="leads the team" checked={me.lead} onChange={e => save({ lead: e.target.checked })} /></dd></>}
        <dt>grade</dt><dd style={{ display: "flex", alignItems: "center", gap: 8 }}><select className="sel" aria-label="grade" value={me.grade || ""} disabled={!staff.writable} title={locked}
                                  onChange={e => save({ grade: e.target.value || null })}>
          <option value="">no grade</option>
          {staff.catalog.grades.map(g => <option key={g.id} value={g.id}>{g.name}</option>)}
        </select> <GradeSign grade={staffEntry(staff, "grades", me.grade)} size={16} /></dd>
        <dt>since</dt><dd><input type="date" className="txt" aria-label="with us since" value={me.joined || ""} disabled={!staff.writable} title={locked}
                                 style={{ width: 150 }} onChange={e => save({ joined: e.target.value || null })} />
          {me.joined && <span className="muted"> {servedFor(me.joined, new Date())}</span>}</dd>
      </dl>
      {me.medals.map(a => {
        const medal = staffEntry(staff, "medals", a.medal) || { name: a.medal };
        return (
          <div key={a.id} className="medal-line">
            <StaffPicture entry={medal} kind="medal" size={44} />
            <div><b>{medal.name}</b> <span className="muted">{(a.awarded_at || "").slice(0, 10)}, from {a.awarded_by}</span>
              <div>{a.motivation}</div></div>
            {staff.writable && <button className="btn ghost" onClick={() => takeBack(a)}>take back</button>}
          </div>
        );
      })}
      <button className="btn" data-give-medal disabled={!staff.writable} title={locked} onClick={() => setGiving(true)} style={{ margin: "8px 0 4px" }}>give a medal</button>
      <StaffError text={err} />
      {giving && <AwardModal staff={staff} cousin={cousin} onClose={() => setGiving(false)} />}
    </div>
  );
}

// The nominations that wait for the operator, on top of the Staff page.
function StaffNominations({ staff, cousins }) {
  const [giving, setGiving] = React.useState(null);
  const [err, setErr] = React.useState("");
  // The dialog outlives the last nomination: it still sends the message, and
  // says so when that fails.
  if (!staff || !((staff.nominations || []).length || giving || err)) return null;
  const who = (slug) => cousins.find(c => c.slug === slug) || { slug, name: slug };
  return (
    <div className="staff-nominations" data-nominations>
      {staff.nominations.map(n => {
        const medal = staffEntry(staff, "medals", n.medal) || { name: n.medal };
        return (
          <div key={n.id} className="medal-line">
            <StaffPicture entry={medal} kind="medal" size={44} />
            <div><b>{who(n.nominated_by).name}</b> nominates <b>{who(n.cousin).name}</b> for <b>{medal.name}</b>
              <div>{n.reason}</div>{n.proof && <div className="muted">proof: {n.proof}</div>}</div>
            {staff.writable && <span style={{ display: "flex", gap: 6 }}>
              <button className="btn primary" onClick={() => setGiving(n)}>give it</button>
              <button className="btn" onClick={async () => setErr(await staffWrite("POST", `nominations/${n.id}/decline`))}>decline</button></span>}
          </div>
        );
      })}
      <StaffError text={err} />
      {giving && <AwardModal staff={staff} cousin={who(giving.cousin)} nomination={giving} onClose={() => setGiving(null)} />}
    </div>
  );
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
  { kind: "medal", key: "medals", label: "medals", fields: ["name", "meaning"] },
];

function StaffEntryRow({ staff, list, entry, onMove, first, last, onError }) {
  const [draft, setDraft] = React.useState(entry);
  React.useEffect(() => { setDraft(entry); }, [entry.name, entry.department, entry.meaning, entry.sign]);
  const open = list.kind === "team" || staff.writable;
  const path = `catalog/${list.kind}/${encodeURIComponent(entry.id)}`;
  const save = async (changes) => onError(await staffWrite("POST", path, changes));
  const upload = async (file) => {
    if (!file) return;
    try { onError(await staffWrite("POST", path + "/picture", { data: await pictureData(file) })); }
    catch (e) { onError(String(e.message || e)); }
  };
  const remove = async () => {
    if (window.confirm(`Remove the ${list.kind} "${entry.name}"?` + (list.kind === "team" ? " Its cousins are on no team then." : "")))
      onError(await staffWrite("DELETE", path));
  };
  return (
    <div className="staff-entry" data-entry={entry.id}>
      {list.kind === "grade"
        ? <GradeSign grade={entry} size={20} />
        : <label className="staff-upload" title={staff.writable ? "choose a picture (PNG, JPEG or WebP)" : "log in to change the picture"}>
            <StaffPicture entry={entry} kind={list.kind} size={40} />
            <input type="file" accept="image/png,image/jpeg,image/webp" disabled={!staff.writable}
                   aria-label={`picture of ${entry.name}`} onChange={e => { upload(e.target.files[0]); e.target.value = ""; }} />
          </label>}
      {list.fields.map(f => (
        <input key={f} className="txt" aria-label={`${f} of ${entry.name}`} placeholder={f} value={draft[f] || ""} disabled={!open}
               onChange={e => setDraft({ ...draft, [f]: e.target.value })}
               onKeyDown={e => { if (e.key === "Enter") e.target.blur(); }}
               onBlur={() => { if ((draft[f] || "") !== (entry[f] || "")) save({ [f]: draft[f] || "" }); }} />
      ))}
      {list.kind === "grade" && <select className="sel" aria-label={`sign of ${entry.name}`} value={entry.sign || ""} disabled={!open}
                                        onChange={e => save({ sign: e.target.value || null })}>
        <option value="">no sign</option>
        {(staff.signs || []).map(s => <option key={s} value={s}>{s}</option>)}
      </select>}
      <button className="btn ghost" disabled={!open || first} onClick={() => onMove(-1)} aria-label={`move ${entry.name} up`}>↑</button>
      <button className="btn ghost" disabled={!open || last} onClick={() => onMove(1)} aria-label={`move ${entry.name} down`}>↓</button>
      <button className="btn ghost" disabled={!open} onClick={remove}>remove</button>
    </div>
  );
}

// The lists themselves: create, rename, order, remove, and their pictures.
function StaffListsModal({ staff, onClose }) {
  const [tab, setTab] = React.useState("team");
  const [name, setName] = React.useState("");
  const [err, setErr] = React.useState("");
  const list = STAFF_LISTS.find(l => l.kind === tab);
  const rows = staff.catalog[list.key];
  const open = tab === "team" || staff.writable;
  const add = async () => {
    const refused = await staffWrite("POST", `catalog/${tab}`, { name });
    setErr(refused);
    if (!refused) setName("");
  };
  const move = async (at, by) => {
    const ids = rows.map(r => r.id);
    const [moved] = ids.splice(at, 1);
    ids.splice(at + by, 0, moved);
    setErr(await staffWrite("POST", `order/${tab}`, { ids }));
  };
  return (
    <StaffModal title="teams, grades and medals" onClose={onClose} width={860}>
      <div className="radio-row">
        {STAFF_LISTS.map(l => <button key={l.kind} className={tab === l.kind ? "sel" : ""} onClick={() => { setTab(l.kind); setErr(""); }}>{l.label}</button>)}
      </div>
      {!open && <div className="muted" style={{ margin: "8px 0" }}>Log in as a console user to change the {list.label}.</div>}
      {rows.map((entry, i) => (
        <StaffEntryRow key={entry.id} staff={staff} list={list} entry={entry} first={i === 0} last={i === rows.length - 1}
                       onMove={(by) => move(i, by)} onError={setErr} />
      ))}
      <div className="staff-entry">
        <input className="txt" value={name} disabled={!open} placeholder={`a new ${tab}'s name`} aria-label={`new ${tab}`}
               onChange={e => setName(e.target.value)} onKeyDown={e => { if (e.key === "Enter" && name.trim()) add(); }} />
        <button className="btn primary" disabled={!open || !name.trim()} onClick={add}>{I.plus} add</button>
      </div>
      <StaffError text={err} />
    </StaffModal>
  );
}

// Who left, folded: their archive's day, the grade and medals they had.
function StaffFormer({ staff }) {
  const [open, setOpen] = React.useState(false);
  const former = (staff && staff.former) || [];
  if (!former.length) return null;
  return (
    <div style={{ marginTop: 26 }}>
      <button className="btn ghost" aria-expanded={open} onClick={() => setOpen(v => !v)}>{open ? "▾" : "▸"} {former.length} who left</button>
      {open && former.map(p => (
        <div key={p.slug} className="staff-former">
          <GradeSign grade={staffEntry(staff, "grades", p.grade)} /> <span>{p.slug}</span>
          <span className="muted">{p.left || ""}</span> <MedalRow staff={{ ...staff, people: former }} slug={p.slug} size={22} />
        </div>
      ))}
    </div>
  );
}

Object.assign(window, {
  NO_TEAM, staffPerson, staffEntry, staffGroups, staffAssignments, staffSections, byRank, useStaff, refreshStaff, staffWrite,
  GradeSign, StaffPicture, MedalRow, StaffPanel, StaffNominations, StaffListsModal, StaffFormer,
});
