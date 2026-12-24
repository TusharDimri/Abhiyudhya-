/* A coordinator (district manager) gets a trainer who can't sign in back in,
   from the Trainers tab: "Reset password?" -> a new one-time password, shown
   once with the username to pass on. The trainer then chooses their own when
   they sign in (api/users.py reset_trainer_password). */
import { useMutation } from "@tanstack/react-query";
import api, { apiError } from "../lib/api";
import LoginCreated from "./LoginCreated";

export default function TrainerPasswordReset({ row, onClose }) {
  const reset = useMutation({
    mutationFn: async () => (await api.post(`/users/trainers/${row.id}/reset-password`)).data,
  });

  if (reset.data) {
    return <LoginCreated reset name={reset.data.full_name} username={reset.data.email} password={reset.data.password} onDone={onClose} />;
  }
  return (
    <div className="overlay center" onMouseDown={(e) => e.target === e.currentTarget && !reset.isPending && onClose()}>
      <div className="modal modal-confirm" role="dialog" aria-label="Reset password">
        <header><h3 style={{ margin: 0 }}>Reset this trainer's password?</h3></header>
        <div className="body">
          <p><strong>{row.full_name}</strong>{row.school_name ? ` · ${row.school_name}` : ""}</p>
          <p className="muted">
            Their current password stops working and a new one-time password is shown here for you to give them.
            When they sign in with it, they choose a password of their own. A login locked by wrong passwords opens again too.
          </p>
          {reset.isError && <div className="field-error" role="alert">{apiError(reset.error)}</div>}
        </div>
        <footer className="row" style={{ justifyContent: "flex-end" }}>
          <button type="button" className="btn btn-ghost" disabled={reset.isPending} onClick={onClose}>Cancel</button>
          <button type="button" className="btn btn-primary" disabled={reset.isPending} onClick={() => reset.mutate()}>
            {reset.isPending ? "Resetting…" : "Reset password"}
          </button>
        </footer>
      </div>
    </div>
  );
}
