/* "View": everything the trainer filled in on a record (attendance, a class,
   a field visit, a guest lecture), read-only, in a window over the list.
   The fields come from the module's own form, so it always matches it. */
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { X } from "lucide-react";
import api from "../lib/api";
import { useBootstrap } from "../hooks/useBootstrap";
import { toDMY } from "../lib/dates";
import { optionText } from "../lib/fieldOptions";
import { VERIFICATION_LABELS } from "../lib/roleUi";
import { isPhotoKey } from "../lib/upload";
import Badge from "./Badge";
import DistanceDot from "./DistanceDot";

const EMPTY = <span className="muted">—</span>;
// shown as a placeholder while the full record (photos, the student list) loads
const LOADS = ["studentmarks", "file", "photo", "pdf", "report"];

// a moment the server stamped (naive UTC) as the viewer's own date and time
function stamped(iso) {
  if (!iso) return null;
  const d = new Date(iso.endsWith("Z") || iso.includes("+") ? iso : `${iso}Z`);
  if (Number.isNaN(d.getTime())) return null;
  return `${d.toLocaleDateString("en-GB")} at ${d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })}`;
}

// the name behind an id: a name the server sent (trainer_name ...) or a list
// the page already has (labs, job roles ...)
function nameFor(field, value, data, boot) {
  const sent = data[field.name.replace(/_id$/, "_name")];
  if (sent) return sent;
  const hit = Object.values(boot?.options || {}).flat()
    .find((o) => o && String(o.value) === String(value));
  return hit?.label ?? String(value);
}

function Students({ marks }) {
  if (!marks?.length) return EMPTY;
  const came = marks.filter((m) => m.present).length;
  // present first, then by roll number
  const rows = [...marks].sort((a, b) => (b.present - a.present)
    || String(a.roll_number || "").localeCompare(String(b.roll_number || ""), undefined, { numeric: true }));
  return (
    <div className="view-students">
      <div><b>{came} of {marks.length}</b> attended</div>
      <div className="table-wrap view-table-wrap">
        <table className="data view-table">
          <thead><tr><th>#</th><th>Roll no.</th><th>Name</th><th>Section</th><th>Attended</th></tr></thead>
          <tbody>
            {rows.map((m, i) => (
              <tr key={m.student_id || i}>
                <td className="muted">{i + 1}</td>
                <td>{m.roll_number || "—"}</td>
                <td>{m.student_name || "Student"}</td>
                <td>{m.section || "—"}</td>
                <td><span className={`view-tag ${m.present ? "ok" : ""}`}>{m.present ? "Present" : "Absent"}</span></td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

// a photo, opening full size; one this browser can't show (the server couldn't
// make it a JPEG): a link to the file instead of a broken picture
function Photo({ src, label }) {
  const [broken, setBroken] = useState(false);
  if (broken) return <a href={src} target="_blank" rel="noreferrer">Open {label.toLowerCase()} (this browser can't show it here)</a>;
  return (
    <a href={src} target="_blank" rel="noreferrer">
      <img className="view-photo" src={src} alt={label} onError={() => setBroken(true)} />
    </a>
  );
}

function valueOf(f, data, boot) {
  const v = data[f.name];
  if (f.type === "studentmarks") return <Students marks={v} />;
  if (f.type === "pdf") {
    const src = data[f.name.replace(/_url$/, "_src")];
    if (src) return <a href={src} target="_blank" rel="noreferrer">Open {f.label.toLowerCase()} (PDF)</a>;
    return v ? <span className="muted">Attached (not available here)</span> : <span className="muted">None</span>;
  }
  // a report: a photo of it shows here; a PDF or Word file opens
  if (f.type === "report") {
    const src = data[f.name.replace(/_url$/, "_src")];
    if (!src) return v ? <span className="muted">Attached (not available here)</span> : <span className="muted">None</span>;
    if (isPhotoKey(v)) return <Photo src={src} label={f.label} />;
    const kind = /\.docx?$/i.test(String(v).split("?")[0]) ? "Word file" : "PDF";
    return <a href={src} target="_blank" rel="noreferrer">Open {f.label.toLowerCase()} ({kind})</a>;
  }
  if (f.type === "file" || f.type === "photo") {
    const src = data[f.name.replace(/_url$/, "_src")];
    if (src) return <Photo src={src} label={f.label} />;
    return v ? <span className="muted">Photo attached (not available here)</span> : <span className="muted">No photo</span>;
  }
  if (v === null || v === undefined || v === "" || (Array.isArray(v) && !v.length)) return EMPTY;
  if (typeof v === "boolean") return v ? "Yes" : "No";
  if (f.type === "date" || /(^|_)date$/.test(f.name)) return toDMY(v);
  if (f.type === "time") return String(v).slice(0, 5);
  if (f.name === "class_grade") return `Class ${v}`;
  // (ids - a trainer's job roles - shown by name; names stay as they are)
  if (f.type === "multiselect")
    return (Array.isArray(v) ? v : String(v).split(",")).map((x) => nameFor({ name: "" }, String(x).trim(), {}, boot)).join(", ");
  if (f.type === "select" && f.enumKey) {      // a fixed list's value, by its name
    const o = (boot?.enums?.[f.enumKey] || []).find((x) => String(x.value) === String(v));
    if (o) return optionText(o.label);
  }
  if (f.type === "select") return f.optionsKey || f.name.endsWith("_id") ? nameFor(f, v, data, boot) : optionText(String(v));
  return <span className="view-text">{String(v)}</span>;
}

// the form's fields in its own sections ("Student", "Family" ...), in order
function sectionsOf(fields) {
  const out = [];
  for (const f of fields) {
    if (f.hidden) continue;
    const name = f.group || "";
    let sec = out.find((s) => s.name === name);
    if (!sec) out.push((sec = { name, fields: [] }));
    sec.fields.push(f);
  }
  return out;
}

/* `title` / `subtitle`: instead of "<record> · <date>" and who filled it in.
   `footer(rec)`: buttons of the caller's own (e.g. Verify) beside Close.
   `children(rec)`: more below the fields (a student's history, their TC). */
export default function RecordView({ mod, resource, row, onClose, title, subtitle, footer, children }) {
  const { data: boot } = useBootstrap();
  const { data, isLoading, isError } = useQuery({
    queryKey: ["view", resource, row.id],
    queryFn: async () => (await api.get(`/${resource}/${row.id}`)).data,
  });
  const rec = data || row;
  const when = rec.date || rec.reporting_date;
  // which of the day's two it is (daily attendance)
  const punch = mod.punch?.labels[rec[mod.punch.key]];
  const sections = sectionsOf(mod.fields);
  // when it was filled in: where the trainer detected their location, else when it was saved
  const recorded = mod.showRecordedAt ? stamped(rec.location_captured_at || rec.created_at) : null;
  const filledBy = rec.trainer_name || rec.filled_by_name;

  return (
    <div className="overlay center" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal" role="dialog" aria-label={`${mod.singular} details`}>
        <header>
          <div>
            <h3 style={{ margin: 0 }}>{title || `${mod.singular}${punch ? ` · ${punch}` : ""}${when ? ` · ${toDMY(when)}` : ""}`}</h3>
            <span className="drawer-sub">
              {subtitle || <>
                {filledBy ? `Filled in by ${filledBy}` : "Filled in by the trainer"}
                {rec.school_name ? ` · ${rec.school_name}` : ""}
              </>}
            </span>
          </div>
          <button type="button" className="close" onClick={onClose} aria-label="Close"><X size={18} strokeWidth={2} /></button>
        </header>
        <div className="body">
          {(recorded || rec.endorsement_status || rec.verification_status || rec.distance_from_school_m !== undefined) && (
            <div className="view-status">
              {recorded && <span>Recorded on <b>{recorded}</b></span>}
              {rec.verification_status && (
                <span>Verification: <Badge value={rec.verification_status} label={optionText(rec.verification_status)} />
                  {rec.verified_by_name && <> by <b>{rec.verified_by_name}</b></>}</span>
              )}
              {rec.endorsement_status && (
                <span>Verification: <Badge value={rec.endorsement_status} label={VERIFICATION_LABELS[rec.endorsement_status]} />
                  {rec.verified_by_name && <> by <b>{rec.verified_by_name}</b></>}</span>
              )}
              {rec.distance_from_school_m !== undefined && (
                <span>Distance from school: <DistanceDot metres={rec.distance_from_school_m} /></span>
              )}
            </div>
          )}
          {isError && <div className="form-error">Couldn't load the full record - showing what the list has.</div>}
          {sections.map((sec) => (
            <section key={sec.name || "-"} className="view-section">
              {sections.length > 1 && sec.name && <h4 className="view-section-title">{sec.name}</h4>}
              <dl className="view-grid">
                {sec.fields.map((f) => (
                  <div key={f.name} className={`view-item ${["textarea", "studentmarks", "file"].includes(f.type) ? "wide" : ""}`}>
                    <dt>{f.label}</dt>
                    <dd>{isLoading && LOADS.includes(f.type) ? <div className="skeleton" style={{ width: "60%", height: 14 }} aria-label="Loading" /> : valueOf(f, rec, boot)}</dd>
                  </div>
                ))}
              </dl>
            </section>
          ))}
          {children ? children(rec) : null}
        </div>
        <footer>
          {footer ? footer(rec) : <button type="button" className="btn btn-primary" onClick={onClose}>Close</button>}
        </footer>
      </div>
    </div>
  );
}
