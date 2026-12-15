import { useEffect, useRef } from "react";
import Badge from "./Badge";
import { Plus } from "lucide-react";
import DistanceDot, { EndorsementDot } from "./DistanceDot";
import { isISODate, toDMY } from "../lib/dates";

// a student who has left for good - only their record is shown then
const isGone = (r) => r.leaving_stage === "left" || ["Dropped Out", "Transferred Out"].includes(r.enrolment_status);
// where a leaving student is, for those who aren't the next to act
const LEAVING_NOTE = { requested: "Leaving · TC pending", tc_issued: "Leaving · TC issued" };

/* `group` (a module's `punch`): each trainer's day as its own rows - Punch In,
   then Punch Out - with the day's cells (date, trainer) written once beside
   them. `showMissing`: a punch not marked gets a "Not marked" row. */
function groupDays(rows, group, showMissing) {
  const slots = Object.keys(group.labels);
  const days = new Map();
  for (const r of rows) {
    const k = group.by.map((c) => r[c]).join("|");
    if (!days.has(k)) days.set(k, []);
    days.get(k).push(r);
  }
  return [...days.values()].flatMap((day) => {
    const out = [...day];
    if (showMissing) {
      for (const slot of slots) {
        if (day.some((r) => r[group.key] === slot)) continue;
        const shared = Object.fromEntries([...group.by, ...group.span].map((c) => [c, day[0][c]]));
        out.push({ ...shared, id: `${day[0].id}-${slot}`, [group.key]: slot, _missing: true });
      }
    }
    const at = (r) => { const i = slots.indexOf(r[group.key]); return i < 0 ? slots.length : i; };
    out.sort((a, b) => at(a) - at(b));
    return out.map((r, i) => ({ ...r, _span: i === 0 ? out.length : 0 }));
  });
}

// Presentational, server-driven table with sortable headers + skeleton loader.
/* `select` (optional) puts a tick box on each row it allows, and one in the
   header for every such row on this page: { can(row), ids: Set, toggle(id),
   setAll(ids) } - e.g. the Principal ticking attendance to verify at once. */
export default function DataTable({ columns, rows, loading, sort, order, onSort, onEdit, onDelete, onRestore, restoring, onRowAction, rowActions, canWrite, emptyHint, emptyAction, onEmptyAction, flashId, select, group, showMissing }) {
  const showActions = canWrite || onDelete || (rowActions && rowActions.length);
  const shown = group ? groupDays(rows, group, showMissing) : rows;
  const spans = new Set(group?.span || []);
  // a "Not marked" row: one cell across everything after its punch
  const restCount = columns.filter((c) => !spans.has(c.key) && c.key !== group?.key).length + (showActions ? 1 : 0);
  const pickable = select && !loading ? rows.filter((r) => select.can(r)).map((r) => String(r.id)) : [];
  const picked = pickable.filter((id) => select.ids.has(id)).length;
  const allBox = useRef(null);
  useEffect(() => {
    if (allBox.current) allBox.current.indeterminate = picked > 0 && picked < pickable.length;
  }, [picked, pickable.length]);
  // the row a notification pointed at: brought into view, then it flashes
  const flashRow = useRef(null);
  useEffect(() => {
    if (flashId && flashRow.current) flashRow.current.scrollIntoView({ behavior: "smooth", block: "center" });
  }, [flashId, rows]);
  const statusShown = columns.some((c) => c.key === "status_label");
  return (
    <div className="card">
      <div className="table-wrap">
        <table className={group ? "data grouped" : "data"}>
          <thead>
            <tr>
              {select && (
                <th className="no-sort select-col">
                  <input ref={allBox} type="checkbox" aria-label="Select all on this page"
                    disabled={!pickable.length} checked={pickable.length > 0 && picked === pickable.length}
                    onChange={(e) => select.setAll(e.target.checked ? pickable : [])} />
                </th>
              )}
              {columns.map((c) => {
                const active = sort === c.key;
                return (
                  <th
                    key={c.key}
                    className={c.sortable === false ? "no-sort" : ""}
                    onClick={() => c.sortable !== false && onSort(c.key)}
                  >
                    {c.label}
                    {active ? (order === "asc" ? " ▲" : " ▼") : ""}
                  </th>
                );
              })}
              {showActions ? <th className="no-sort">Actions</th> : null}
            </tr>
          </thead>
          <tbody>
            {loading
              ? Array.from({ length: 6 }).map((_, i) => (
                  <tr key={i}>
                    {select && <td className="select-col" />}
                    {columns.map((c) => (
                      <td key={c.key}><div className="skeleton" style={{ width: `${50 + ((i * 7 + c.key.length) % 40)}%` }} /></td>
                    ))}
                    {showActions ? <td><div className="skeleton" style={{ width: 70 }} /></td> : null}
                  </tr>
                ))
              : shown.map((r) => r._missing ? (
                  // a punch not marked that day
                  <tr key={r.id} className={`row-missing ${r._span ? "row-group-start" : ""}`}>
                    {select && <td className="select-col" />}
                    {columns.filter((c) => (r._span || !spans.has(c.key)) && (spans.has(c.key) || c.key === group.key)).map((c) => (
                      <td key={c.key} rowSpan={spans.has(c.key) ? r._span : undefined} className={spans.has(c.key) ? "cell-span" : undefined}>
                        {cell(c, r)}
                      </td>
                    ))}
                    <td colSpan={restCount} className="muted">Not marked</td>
                  </tr>
                ) : (
                  <tr key={r.id} ref={flashId && String(r.id) === String(flashId) ? flashRow : null}
                    className={[flashId && String(r.id) === String(flashId) ? "row-flash" : "",
                      select?.ids.has(String(r.id)) ? "row-picked" : "",
                      r.is_deleted ? "row-deleted" : "",
                      group && r._span ? "row-group-start" : ""].filter(Boolean).join(" ") || undefined}>
                    {select && (
                      <td className="select-col">
                        {select.can(r) && (
                          <input type="checkbox" aria-label="Select this record"
                            checked={select.ids.has(String(r.id))} onChange={() => select.toggle(String(r.id))} />
                        )}
                      </td>
                    )}
                    {columns.filter((c) => !group || r._span || !spans.has(c.key)).map((c) => (
                      <td key={c.key} rowSpan={group && spans.has(c.key) ? r._span : undefined}
                        className={group && spans.has(c.key) ? "cell-span" : undefined}>
                        {cell(c, r)}
                      </td>
                    ))}
                    {showActions ? (
                      <td>
                        {r.is_deleted ? (
                        // soft-deleted (still in the database): it can only come back
                        <div className="cell-actions">
                          {onRestore && (
                            <button className="btn btn-accent btn-sm" disabled={String(restoring) === String(r.id)} onClick={() => onRestore(r)}>
                              {String(restoring) === String(r.id) ? "Restoring…" : "Restore"}
                            </button>
                          )}
                        </div>
                        ) : isGone(r) && rowActions?.includes("record") ? (
                        // a student who has left: their record and history, nothing more
                        <div className="cell-actions">
                          <button className="btn btn-ghost btn-sm" onClick={() => onRowAction("record", r)}>View</button>
                        </div>
                        ) : (
                        <div className="cell-actions">
                          {rowActions?.includes("pdf") && (r.document_src
                            ? <a className="btn btn-ghost btn-sm" href={r.document_src} target="_blank" rel="noreferrer">View PDF</a>
                            : <span className="muted">PDF not available</span>)}
                          {rowActions?.includes("view") && (
                            <button className="btn btn-ghost btn-sm" onClick={() => onRowAction("view", r)}>View</button>
                          )}
                          {rowActions?.includes("endorse") && r.endorsement_status !== "endorsed" && !r.past_year && (
                            <button className="btn btn-ghost btn-sm" onClick={() => onRowAction("endorse", r)}>Verify</button>
                          )}
                          {rowActions?.includes("transition") && (
                            <button className="btn btn-ghost btn-sm" onClick={() => onRowAction("transition", r)}>Update status</button>
                          )}
                          {rowActions?.includes("resolve") && r.workflow_status !== "resolved" && r.maintenance_status !== "Resolved" && (
                            <button className="btn btn-primary btn-sm" onClick={() => onRowAction("resolve", r)}>Resolve</button>
                          )}
                          {rowActions?.includes("maintenance") && (
                            <button className="btn btn-ghost btn-sm" onClick={() => onRowAction("maintenance", r)}>Update status</button>
                          )}
                          {/* a VT still working: an org admin's remark on their performance */}
                          {rowActions?.includes("remark") && r.trainer_status !== "exited" && (
                            <button className="btn btn-ghost btn-sm" onClick={() => onRowAction("remark", r)}>Remark</button>
                          )}
                          {rowActions?.includes("history") && (
                            <button className="btn btn-ghost btn-sm" onClick={() => onRowAction("history", r)}>History</button>
                          )}
                          {rowActions?.includes("verify") && !r.past_year && (
                            <button className="btn btn-ghost btn-sm" onClick={() => onRowAction("verify", r)}>Verify</button>
                          )}
                          {/* leaving: trainer marks -> principal records the TC -> org admin confirms */}
                          {rowActions?.includes("status") && r.enrolment_status === "Studying" && !r.leaving_stage && !r.past_year && (
                            <button className="btn btn-ghost btn-sm" onClick={() => onRowAction("status", r)}>Mark as left</button>
                          )}
                          {rowActions?.includes("tc") && r.leaving_stage === "requested" && (
                            <button className="btn btn-primary btn-sm" onClick={() => onRowAction("tc", r)}>TC Issued</button>
                          )}
                          {rowActions?.includes("leftverify") && r.leaving_stage === "tc_issued" && (
                            <button className="btn btn-primary btn-sm" onClick={() => onRowAction("leftverify", r)}>Verify TC</button>
                          )}
                          {LEAVING_NOTE[r.leaving_stage] && !statusShown && !(rowActions?.includes("tc") && r.leaving_stage === "requested")
                            && !(rowActions?.includes("leftverify") && r.leaving_stage === "tc_issued") && (
                            <span className="leaving-note">{LEAVING_NOTE[r.leaving_stage]}</span>
                          )}
                          {/* a finished academic year is closed: nothing in it changes */}
                          {r.past_year && (canWrite || rowActions?.some((a) => ["endorse", "verify", "status"].includes(a))) && (
                            <span className="closed-note" title="From a previous academic year - it can't be changed">Closed year</span>
                          )}
                          {canWrite && !r.past_year && <button className="btn btn-ghost btn-sm" onClick={() => onEdit(r)}>Edit</button>}
                          {onDelete && <button className="btn btn-danger btn-sm" onClick={() => onDelete(r)}>Delete</button>}
                        </div>
                        )}
                      </td>
                    ) : null}
                  </tr>
                ))}
          </tbody>
        </table>
      </div>
      {!loading && rows.length === 0 && (
        <div className="empty">
          {/* say what this screen means for the person looking at it, and
              offer the next step rather than a dead end */}
          <div className="empty-text">{emptyHint || "No records found."}</div>
          {emptyAction && (
            <button type="button" className="btn btn-accent btn-sm" onClick={onEmptyAction}>
              <Plus size={15} /> {emptyAction}
            </button>
          )}
        </div>
      )}
    </div>
  );
}

function cell(c, r) {
  if (c.dot === "distance") return <DistanceDot metres={r[c.key]} />;
  if (c.dot === "endorsement") return <EndorsementDot value={r[c.key]} />;
  if (c.badge) return <Badge value={r[c.key]} label={c.valueLabels?.[r[c.key]]} />;
  if (c.tag) return r[c.key] ? <span className={`punch-tag punch-${r[c.key]}`}>{c.tag[r[c.key]] || r[c.key]}</span> : format(null);
  if (c.valueLabels) return format(c.valueLabels[r[c.key]] ?? r[c.key]);
  return format(r[c.key]);
}

function format(v) {
  if (v === null || v === undefined || v === "") return <span className="muted">—</span>;
  if (v === true) return "Yes";
  if (v === false) return "No";
  if (isISODate(v)) return toDMY(v);
  if (typeof v === "string" && /^\d{2}:\d{2}:\d{2}$/.test(v)) return v.slice(0, 5);
  return String(v);
}
