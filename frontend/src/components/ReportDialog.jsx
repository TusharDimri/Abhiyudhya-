/* The trainer who recorded a field visit or guest lecture adds its report
   after saving it - reports are written afterwards, often on paper or in Word
   (api/workflow.py add_report): a PDF, a Word file or a photo of the written
   report. Only the report changes; the rest stays as it was saved. */
import { useState } from "react";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import api, { apiError } from "../lib/api";
import { isReportFile, REPORT_ACCEPT, uploadFile } from "../lib/upload";
import { useToast } from "../lib/toast";
import { toDMY } from "../lib/dates";

export default function ReportDialog({ resource, row, onClose }) {
  const qc = useQueryClient();
  const { push } = useToast();
  const [file, setFile] = useState(null);
  const [err, setErr] = useState("");
  const replacing = !!row.report_url;

  const save = useMutation({
    mutationFn: async () => {
      const key = await uploadFile(file);
      return (await api.post(`/workflow/${resource}/${row.id}/report`, { report_url: key })).data;
    },
    onSuccess: () => {
      push(replacing ? "Report replaced" : "Report added", "success");
      for (const k of [["list", resource], ["view", resource]]) qc.invalidateQueries({ queryKey: k });
      onClose();
    },
    onError: (e) => setErr(apiError(e) || "The report couldn't be uploaded - check the connection and try again."),
  });

  const pick = (f) => {
    setErr("");
    if (f && !isReportFile(f)) { setFile(null); setErr("Choose a PDF, a Word file or a photo of the report."); return; }
    setFile(f || null);
  };

  return (
    <div className="overlay center" onMouseDown={(e) => e.target === e.currentTarget && !save.isPending && onClose()}>
      <div className="modal modal-confirm" role="dialog" aria-label={replacing ? "Replace the report" : "Add the report"}>
        <header><h3 style={{ margin: 0 }}>{replacing ? "Replace the report" : "Add the report"}</h3></header>
        <div className="body">
          <p style={{ marginTop: 0 }}>
            <strong>{row.organisation_name || row.topic || "This entry"}</strong>
            {row.reporting_date ? ` · ${toDMY(row.reporting_date)}` : ""}
          </p>
          <div className="field">
            <label>Report</label>
            <input type="file" className="input" accept={REPORT_ACCEPT} disabled={save.isPending}
              onChange={(e) => pick(e.target.files?.[0])} />
            <span className="hint">A PDF, a Word file or a photo of the written report.</span>
          </div>
          <p className="muted" style={{ marginBottom: 0 }}>
            {replacing ? `It replaces the report attached now (${String(row.report_url).split("/").pop()}). ` : ""}
            Only the report is added - the rest of the entry stays as you saved it.
          </p>
          {err && <div className="field-error" role="alert" style={{ marginTop: ".6rem" }}>{err}</div>}
        </div>
        <footer className="row" style={{ justifyContent: "flex-end" }}>
          <button type="button" className="btn btn-ghost" disabled={save.isPending} onClick={onClose}>Cancel</button>
          <button type="button" className="btn btn-primary" disabled={!file || save.isPending} onClick={() => save.mutate()}>
            {save.isPending ? "Uploading…" : replacing ? "Replace report" : "Add report"}
          </button>
        </footer>
      </div>
    </div>
  );
}
