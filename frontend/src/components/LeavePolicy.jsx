/* The organisation's leave policy: one PDF. Trainers and coordinators open
   it here; the org admin uploads it, and later replaces it with a new one
   (api/leave_policy.py). On a computer the PDF shows on the page; on a phone,
   whose browser can't show a PDF inside a page, it opens on its own. */
import { useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { ExternalLink, FileText, Upload } from "lucide-react";
import api, { apiError } from "../lib/api";
import { useAuth } from "../lib/auth";
import { useToast } from "../lib/toast";
import { uploadFile } from "../lib/upload";
import Icon from "./Icon";

// "2026-12-24T09:15:00" (UTC, as the server stamps it) -> "24/12/2026"
function day(iso) {
  if (!iso) return "";
  const d = new Date(/Z|[+-]\d{2}:?\d{2}$/.test(iso) ? iso : `${iso}Z`);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleDateString("en-GB");
}

export default function LeavePolicy() {
  const { user } = useAuth();
  const { push } = useToast();
  const qc = useQueryClient();
  const picker = useRef(null);
  const [uploading, setUploading] = useState(false);
  const isAdmin = user?.role === "OA";
  const q = useQuery({
    queryKey: ["leave-policy"],
    queryFn: async () => (await api.get("/leave-policy")).data,
  });
  const policy = q.data;

  const upload = async (file) => {
    if (!file) return;
    if (!/\.pdf$/i.test(file.name)) {
      push("The leave policy must be a PDF.", "error");
      return;
    }
    setUploading(true);
    try {
      const key = await uploadFile(file);
      const { data } = await api.put("/leave-policy", { key, name: file.name });
      qc.setQueryData(["leave-policy"], data);
      push(policy?.url ? "Leave policy replaced - everyone now sees the new one" : "Leave policy uploaded - the trainers and coordinators can open it now", "success");
    } catch (e) {
      push(apiError(e), "error");
    } finally {
      setUploading(false);
      if (picker.current) picker.current.value = "";
    }
  };

  return (
    <div className="stack" style={{ gap: "1rem" }}>
      <div className="page-head">
        <div>
          <div className="crumb">Policies</div>
          <h1><span className="page-ico"><Icon name="leave-policy" size={20} /></span>Leave Policy</h1>
        </div>
        {isAdmin && (
          <div className="page-actions">
            <input ref={picker} type="file" accept=".pdf,application/pdf" hidden onChange={(e) => upload(e.target.files?.[0])} />
            <button className="btn btn-accent" onClick={() => picker.current?.click()} disabled={uploading || q.isLoading}>
              <Upload size={16} /> {uploading ? "Uploading…" : policy?.url ? "Replace PDF" : "Upload PDF"}
            </button>
          </div>
        )}
      </div>

      {q.isLoading ? (
        <div className="card card-pad muted">Loading…</div>
      ) : q.isError ? (
        <div className="card card-pad">{apiError(q.error)}</div>
      ) : !policy?.name ? (
        <div className="card card-pad policy-empty">
          <FileText size={28} aria-hidden="true" />
          <div>
            <b>No leave policy yet.</b>
            <div className="muted">
              {isAdmin
                ? "Upload the organisation's leave policy as a PDF. The trainers and the coordinators will find it here, under Leave Policy."
                : "Your organisation admin hasn't uploaded it yet - it will appear here."}
            </div>
          </div>
        </div>
      ) : (
        <>
          <div className="card card-pad policy-head">
            <FileText size={26} aria-hidden="true" />
            <div className="policy-title">
              <b>{policy.name}</b>
              <div className="muted">
                Updated {day(policy.updated_at)}{policy.updated_by_name ? ` by ${policy.updated_by_name}` : ""}
              </div>
            </div>
            {policy.url ? (
              <a className="btn btn-ghost" href={policy.url} target="_blank" rel="noreferrer">
                <ExternalLink size={16} /> Open the PDF
              </a>
            ) : (
              <span className="muted">The file can't be opened right now - try again later.</span>
            )}
          </div>
          {policy.url && <iframe className="policy-frame" src={policy.url} title="Leave policy" />}
        </>
      )}
    </div>
  );
}
