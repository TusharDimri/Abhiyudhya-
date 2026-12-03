/* An org admin's and a district manager's view of where things stand.

   PlaceBreakdown  one row per district (or per school of one district), the
                   figures side by side, so the place that needs a call stands
                   out. A district opens its schools; every figure opens the
                   list behind it, already filtered to that place.
   SilentTrainers  trainers with no attendance in the last few days - who to
                   follow up with.

   Figures come from api/dashboard.py (breakdown, silent-trainers), scoped and
   counted like the lists they open. */
import { useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useQuery } from "@tanstack/react-query";
import { ArrowDown, ArrowLeft, ArrowUp, ChevronRight, Phone } from "lucide-react";
import api from "../lib/api";
import { ALL, setOrgScopeFor } from "../lib/orgScope";
import { toDMY } from "../lib/dates";

// open a list on one place: its district / school picked, these filters on.
// `key` is the list's own pick (lib/orgScope.js) - a tab's, where it has one.
export function useOpenList() {
  const navigate = useNavigate();
  return ({ path, key, scope, params = {} }) => {
    setOrgScopeFor(key, scope);
    const qs = new URLSearchParams(params).toString();
    navigate(qs ? `${path}?${qs}` : path);
  };
}

// where each figure leads; `place` is the row's pick for the target list
const STUDENTS = (role, filter) => (role === "OA" && filter.verification_status
  ? { path: "/app/students", key: "students:verify", params: { tab: "verify" } }   // Verify is on its own tab
  : { path: "/app/students", key: "students", params: filter });
const TARGETS = {
  schools: () => ({ path: "/app/schools", key: "schools", params: { deleted: "active" }, needs: "district" }),
  labs: () => ({ path: "/app/labs", key: "labs", params: { deleted: "active" } }),
  trainers: () => ({ path: "/app/trainers", key: "trainers", params: { deleted: "active" } }),
  students: (role) => STUDENTS(role, { enrolment_status: "Studying" }),
  pending: (role) => STUDENTS(role, { verification_status: "pending" }),
  marked: (role, data) => ({ path: "/app/attendance", key: "attendance", params: { date_from: data.week_from } }),
  vt_issues: () => ({ path: "/app/issues", key: "issues", params: { workflow_status: "open" } }),
  pr_issues: () => ({ path: "/app/principal-issues", key: "principal-issues", params: { workflow_status: "open" } }),
};

const COLUMNS = [
  { key: "schools", label: "Schools", districtOnly: true },
  { key: "labs", label: "Labs" },
  { key: "trainers", label: "VTs", title: "Active vocational trainers (not exited)" },
  { key: "students", label: "Students", title: "Students studying now" },
  { key: "pending", label: "To verify", title: "Students waiting for verification", flag: true },
  { key: "marked", label: "VT attendance · 7 days", title: "Trainers who marked attendance at least once in the last 7 days", meter: true },
  { key: "vt_issues", label: "VT issues", title: "Open VT issues", flag: true },
  { key: "pr_issues", label: "Principal issues", title: "Open principal issues", flag: true },
];

// the share of trainers who marked attendance: its fill carries how well it's going
const share = (marked, of) => (of ? marked / of : null);
const band = (s) => (s == null ? "none" : s >= 0.8 ? "ok" : s >= 0.5 ? "warn" : "bad");
const BAND_WORD = { ok: "On track", warn: "Some missing", bad: "Most missing", none: "No trainers" };

function Meter({ marked, of }) {
  const s = share(marked, of);
  const b = band(s);
  if (s == null) return <span className="muted">—</span>;
  return (
    <span className={`meter-cell ${b}`} title={`${BAND_WORD[b]}: ${marked} of ${of} trainers`}
      aria-label={`${marked} of ${of} trainers marked attendance in the last 7 days`}>
      <span className="meter-track"><span className="meter-fill" style={{ width: `${Math.round(s * 100)}%` }} /></span>
      <span className="meter-figure">{marked}/{of}</span>
    </span>
  );
}

export function PlaceBreakdown({ role }) {
  const [districtId, setDistrictId] = useState("");
  const [sort, setSort] = useState({ key: "name", dir: "asc" });
  const open = useOpenList();
  const q = useQuery({
    queryKey: ["dashboard", "breakdown", districtId],
    queryFn: async () => (await api.get(`/dashboard/breakdown${districtId ? `?district_id=${districtId}` : ""}`)).data,
  });
  const data = q.data;
  const level = data?.level || "district";
  const cols = COLUMNS.filter((c) => !c.districtOnly || level === "district");

  const rows = useMemo(() => {
    const list = [...(data?.rows || [])];
    const val = (r) => (sort.key === "name" ? r.name.trim().toLowerCase()
      : sort.key === "marked" ? share(r.marked, r.trainers) ?? -1 : r[sort.key]);
    list.sort((a, b) => {
      const x = val(a), y = val(b);
      return (x < y ? -1 : x > y ? 1 : 0) * (sort.dir === "asc" ? 1 : -1);
    });
    return list;
  }, [data, sort]);
  const sortBy = (key) => setSort((s) => (s.key === key ? { key, dir: s.dir === "asc" ? "desc" : "asc" }
    : { key, dir: key === "name" ? "asc" : "desc" }));   // a figure: the biggest first

  // the row's place, as the list it opens wants it picked
  const placeFor = (row, needs) => {
    if (level === "district") return needs === "district" ? { district_id: row.id } : { district_id: row.id, school_id: ALL };
    return { district_id: data.district.id, school_id: row.id };
  };
  const go = (col, row) => {
    const t = TARGETS[col](role, data);
    open({ path: t.path, key: t.key, params: t.params, scope: row ? placeFor(row, t.needs) : { district_id: ALL, school_id: "", state_id: ALL } });
  };

  const SortHead = ({ k, label, title }) => (
    <th scope="col" title={title} className={k === "name" ? "" : "num"} aria-sort={sort.key === k ? (sort.dir === "asc" ? "ascending" : "descending") : "none"}>
      <button type="button" className="th-sort" onClick={() => sortBy(k)}>
        {label}{sort.key === k && (sort.dir === "asc" ? <ArrowUp size={12} /> : <ArrowDown size={12} />)}
      </button>
    </th>
  );

  const figure = (col, row, value) => {
    if (col.meter) return <Meter marked={row.marked} of={row.trainers} />;
    const cls = `fig-link ${col.flag && value > 0 ? "flag" : ""} ${value ? "" : "zero"}`;
    return <button type="button" className={cls} onClick={() => go(col.key, row)} title={`Open: ${col.title || col.label}`}>{value.toLocaleString()}</button>;
  };

  return (
    <section className="card place-card">
      <div className="place-head">
        <div>
          <h3>{level === "district" ? "Districts at a glance" : `Schools in ${data?.district?.name || "the district"}`}</h3>
          <span className="chart-sub">
            {level === "district" ? "Open a district to see its schools. " : ""}Every figure opens the list behind it.
          </span>
        </div>
        {data?.can_go_back && (
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => setDistrictId("")}>
            <ArrowLeft size={14} /> All districts
          </button>
        )}
      </div>

      {q.isLoading ? <div className="skeleton" style={{ height: 220, borderRadius: 10 }} aria-label="Loading" />
        : q.isError ? <p className="muted">These figures couldn't be loaded.</p>
        : !rows.length ? <p className="muted">Nothing here yet.</p>
        : (
          <div className="table-wrap">
            <table className="data place-table">
              <thead>
                <tr>
                  <SortHead k="name" label={level === "district" ? "District" : "School"} />
                  {cols.map((c) => <SortHead key={c.key} k={c.key} label={c.label} title={c.title} />)}
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.id}>
                    <th scope="row">
                      {level === "district"
                        ? <button type="button" className="place-name" onClick={() => setDistrictId(r.id)}>{r.name} <ChevronRight size={14} /></button>
                        : <span className="place-name static">{r.name}</span>}
                    </th>
                    {cols.map((c) => <td key={c.key} className="num">{figure(c, r, r[c.key])}</td>)}
                  </tr>
                ))}
              </tbody>
              <tfoot>
                <tr>
                  <th scope="row">Total</th>
                  {cols.map((c) => (
                    <td key={c.key} className="num">
                      {c.meter ? <Meter marked={data.totals.marked} of={data.totals.trainers} /> : data.totals[c.key].toLocaleString()}
                    </td>
                  ))}
                </tr>
              </tfoot>
            </table>
          </div>
        )}
      <div className="meter-key" aria-hidden="true">
        <span className="muted">VT attendance:</span>
        <span className="meter-key-item ok"><i /> 80% or more</span>
        <span className="meter-key-item warn"><i /> 50–79%</span>
        <span className="meter-key-item bad"><i /> under 50%</span>
      </div>
    </section>
  );
}

const SILENT_SHOWN = 6;   // the rest behind "Show all"

export function SilentTrainers() {
  const open = useOpenList();
  const [all, setAll] = useState(false);
  const q = useQuery({
    queryKey: ["dashboard", "silent-trainers"],
    queryFn: async () => (await api.get("/dashboard/silent-trainers")).data,
  });
  const d = q.data;
  const show = (t) => open({
    path: "/app/trainers", key: "trainers", params: { focus: t.id, deleted: "active" },
    scope: t.school_id ? { district_id: t.district_id, school_id: t.school_id } : { district_id: ALL, school_id: "" },
  });

  return (
    <section className="card chart-card silent-card">
      <div className="chart-head">
        <h3>Trainers with no attendance{d ? ` in the last ${d.days} days` : ""}</h3>
        <span className="chart-sub">
          {d ? (d.total ? `${d.total} trainer${d.total === 1 ? "" : "s"} - the longest silent first` : "Every active trainer has marked attendance") : "Active trainers only"}
        </span>
      </div>
      {q.isLoading ? <div className="skeleton" style={{ height: 200, borderRadius: 10 }} aria-label="Loading" />
        : q.isError ? <p className="muted">This list couldn't be loaded.</p>
        : !d.rows.length ? <p className="silent-clear">All clear.</p>
        : (
          <ul className="silent-list">
            {(all ? d.rows : d.rows.slice(0, SILENT_SHOWN)).map((t) => (
              <li key={t.id}>
                <button type="button" className="silent-who" onClick={() => show(t)}>
                  <b>{t.name}</b>
                  <span className="muted">{[t.school_name, t.district_name].filter(Boolean).join(" · ") || "No school set"}</span>
                </button>
                <span className={`silent-when ${t.last_marked ? "" : "never"}`}>
                  {t.last_marked ? `Last marked ${toDMY(t.last_marked)}` : "Never marked"}
                </span>
                {t.phone && <a className="silent-call" href={`tel:${t.phone}`} title={`Call ${t.name}`}><Phone size={14} /> {t.phone}</a>}
              </li>
            ))}
            {!all && d.rows.length > SILENT_SHOWN && (
              <li className="silent-more">
                <button type="button" className="btn btn-ghost btn-sm" onClick={() => setAll(true)}>Show all {d.rows.length}</button>
              </li>
            )}
            {all && d.total > d.rows.length && <li className="muted silent-more">… and {d.total - d.rows.length} more</li>}
          </ul>
        )}
    </section>
  );
}
