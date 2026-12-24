/* What a list's Download puts in its Excel file: the table's own columns,
   then everything else the record's form holds (a trainer's whole profile,
   a field visit's details ...), each value written as the screens show it -
   names rather than ids, dates as DD/MM/YYYY, Yes / No. Pictures and the
   class register stay out: they don't fit in a cell. Sensitive numbers
   (Aadhaar, account no., PAN) arrive from the server already masked. */
import { isISODate, toDMY } from "./dates";
import { optionText } from "./fieldOptions";

const LEFT_OUT = new Set(["photo", "file", "pdf", "studentmarks", "geopoint"]);
const ENDORSEMENT = { endorsed: "Verified", submitted: "Awaiting verification" };

const blank = (v) => v === null || v === undefined || v === "" || (Array.isArray(v) && !v.length);

// a value as the table shows it
function plain(v) {
  if (blank(v)) return "";
  if (v === true) return "Yes";
  if (v === false) return "No";
  if (typeof v === "number") return v;
  if (isISODate(v)) return toDMY(v);
  if (typeof v === "string" && /^\d{2}:\d{2}:\d{2}$/.test(v)) return v.slice(0, 5);
  if (Array.isArray(v)) return v.join(", ");
  return String(v);
}

function columnValue(c, r) {
  const v = r[c.key];
  if (c.dot === "distance") return blank(v) || !Number.isFinite(Number(v)) ? "" : Math.round(Number(v));
  if (c.dot === "endorsement") return plain(ENDORSEMENT[v] ?? v);
  if (c.tag) return plain(c.tag[v] ?? v);
  if (c.valueLabels) return plain(c.valueLabels[v] ?? v);
  if (c.badge && typeof v === "string") return optionText(v);
  return plain(v);
}

// the name behind an id: one the server sent (lab_name ...) or one the page's lists hold
function nameFor(name, value, data, boot) {
  const sent = data[name.replace(/_ids?$/, "_name")] || (name === "social_category_id" ? data.category_name : null);
  if (sent) return sent;
  const hit = Object.values(boot?.options || {}).flat().find((o) => o && String(o.value) === String(value));
  return hit?.label ?? String(value);
}

// a form field's value as the record's View window shows it
function fieldValue(f, data, boot) {
  const v = data[f.name];
  if (f.type === "rows") {          // a profile's table: one row after another
    const cols = f.table?.columns || [];
    return (Array.isArray(v) ? v : [])
      .map((row) => cols.map((c) => fieldValue(c, row, boot)).filter((x) => x !== "").join(", "))
      .filter(Boolean).join(" | ");
  }
  if (blank(v)) return "";
  if (f.type === "report") return decodeURIComponent(String(v).split("?")[0].split("/").pop() || "Attached");
  if (typeof v === "boolean") return v ? "Yes" : "No";
  if (f.type === "date" || /(^|_)date$/.test(f.name) || f.name === "dob") return toDMY(v);
  if (f.type === "time") return String(v).slice(0, 5);
  if (f.type === "number") {
    const n = Number(v);
    return Number.isFinite(n) ? n : String(v);
  }
  if (f.type === "multiselect")
    return (Array.isArray(v) ? v : String(v).split(",")).map((x) => nameFor("", String(x).trim(), {}, boot)).join(", ");
  if (f.type === "select" && f.enumKey) {
    const o = (boot?.enums?.[f.enumKey] || []).find((x) => String(x.value) === String(v));
    if (o) return optionText(o.label);
  }
  if (f.type === "select") return f.optionsKey || f.name.endsWith("_id") ? nameFor(f.name, v, data, boot) : optionText(String(v));
  return plain(v);
}

// when the entry was recorded, in the viewer's own time
function recordedOn(r) {
  const iso = r.location_captured_at || r.created_at;
  if (!iso) return "";
  const d = new Date(/Z|[+-]\d{2}:?\d{2}$/.test(iso) ? iso : `${iso}Z`);
  if (Number.isNaN(d.getTime())) return "";
  return `${d.toLocaleDateString("en-GB")} ${d.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })}`;
}

/* columns: the table's columns as the page shows them; rows: what the
   server's /export sent -> { headers, rows } for makeXlsx */
export function exportSheet({ mod, columns, rows, boot, role }) {
  const out = [];   // [{ label, value(row) }]
  const keys = new Set(columns.map((c) => c.key));
  const labels = new Set();
  const add = (label, value) => {
    const key = String(label).trim().toLowerCase();
    if (labels.has(key)) return;
    labels.add(key);
    out.push({ label, value });
  };

  for (const c of columns) {
    add(c.dot === "distance" ? "Distance from school (m)" : c.label, (r) => columnValue(c, r));
  }
  // where it happened, for a list that doesn't show the school
  if (!keys.has("school_name") && rows.some((r) => r.school_name)) add("School", (r) => plain(r.school_name));

  const covered = (name) => keys.has(name) || keys.has(name.replace(/_ids?$/, "_name"));
  for (const f of mod.fields || []) {
    if (f.hidden || f.computed || LEFT_OUT.has(f.type) || covered(f.name)) continue;
    if (f.onlyFor && !f.onlyFor.includes(role)) continue;
    if (f.hideFor?.includes(role)) continue;
    add(f.label, (r) => fieldValue(f, r, boot));
  }

  if (rows.some((r) => r.verified_by_name)) add("Verified by", (r) => plain(r.verified_by_name));
  if (mod.showRecordedAt) add("Recorded on", recordedOn);

  return {
    headers: out.map((c) => c.label),
    rows: rows.map((r) => out.map((c) => {
      try {
        return c.value(r);
      } catch {
        return "";
      }
    })),
  };
}
