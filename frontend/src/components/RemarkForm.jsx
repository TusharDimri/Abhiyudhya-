/* An org admin's remark on a vocational trainer's performance - the Remark
   button on the Trainers list. The app's usual form: the trainer, today's
   date and the time now are already filled in and can't be changed (the
   server stamps the time it is sent - api/registry.py "trainer-remarks");
   only the remark is written. Sent, it reaches the trainer as a
   notification, which opens as a popup (RemarkPopup.jsx). */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import api, { apiError } from "../lib/api";
import { todayISO } from "../lib/dates";
import { useToast } from "../lib/toast";
import ResourceForm from "./ResourceForm";

const nowTime = () => {
  const d = new Date();
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
};

// its own small form, not a page of its own (so not in lib/modules.js)
const REMARK = {
  singular: "Remark", formTitle: "Remark",
  fields: [
    { name: "trainer_name", label: "Vocational Trainer", autoFor: ["OA"] },
    { name: "remark_date", label: "Date", type: "date", defaultValue: todayISO, readOnlyFor: ["OA"] },
    { name: "remark_time", label: "Time", type: "time", defaultValue: nowTime, readOnlyFor: ["OA"] },
    { name: "remark", label: "Remark", type: "textarea", rows: 6, required: true,   // (up to 2,000 characters - the server checks)
      placeholder: "How is this VT doing? What is going well, and what should improve?",
      hint: "Sent to the VT as a notification. It can't be changed once sent." },
    { name: "trainer_id", label: "Vocational Trainer", autoFor: ["OA"], quiet: true },
  ],
};

export default function RemarkForm({ trainer, boot, role, onClose }) {
  const { push } = useToast();
  const qc = useQueryClient();
  const send = useMutation({
    mutationFn: async (payload) => (await api.post("/trainer-remarks", {
      trainer_id: trainer.id, remark: payload.remark,
    })).data,
    onSuccess: () => {
      push(`Remark sent to ${trainer.full_name}.`, "success");
      qc.invalidateQueries({ queryKey: ["list", "trainer-remarks"] });
      onClose();
    },
    onError: (e) => push(apiError(e), "error"),
  });

  return (
    <ResourceForm
      resource="trainer-remarks"
      mod={REMARK}
      initial={null}
      boot={boot}
      context={{ trainer_id: trainer.id, trainer_name: trainer.full_name }}
      role={role}
      saving={send.isPending}
      onClose={onClose}
      onSubmit={(payload) => send.mutate(payload)}
    />
  );
}
