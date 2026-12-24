/* Setting one's own password, from My Profile. Two boxes - the new password
   and the same again - then Proceed: the button turns into Submit, held back
   for 15 seconds under a reminder to note the password down somewhere safe.
   (Being signed in is the proof asked for; api/auth.py change_password.) */
import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { Eye, EyeOff, TriangleAlert, X } from "lucide-react";
import { useMutation } from "@tanstack/react-query";
import api, { apiError } from "../lib/api";
import { useToast } from "../lib/toast";
import { useReviewGate, reviewLabel } from "./ReviewGate";

export const NOTE_DOWN_SECONDS = 15;

// the server's own rule (utils/security.py), told before it is asked
export function problemWith(pw, again) {
  if (pw.length < 8) return "Use at least 8 characters.";
  if (pw.length > 128) return "Use at most 128 characters.";
  if ([/[A-Z]/, /[a-z]/, /\d/].filter((rx) => rx.test(pw)).length < 2) return "Mix upper and lower case letters and numbers.";
  if (pw !== again) return "The two passwords don't match.";
  return null;
}

export function PasswordBox({ label, value, onChange, readOnly, autoFocus }) {
  const [shown, setShown] = useState(false);
  return (
    <div className="field">
      <label>{label}</label>
      <div className="password-wrap">
        <input className="input" type={shown ? "text" : "password"} value={value} readOnly={readOnly} autoFocus={autoFocus}
          onChange={(e) => onChange(e.target.value)} autoComplete="new-password" placeholder="••••••••" />
        <button type="button" className="password-toggle" onClick={() => setShown((v) => !v)}
          aria-label={shown ? "Hide password" : "Show password"} title={shown ? "Hide password" : "Show password"}>
          {shown ? <EyeOff size={18} /> : <Eye size={18} />}
        </button>
      </div>
    </div>
  );
}

export default function ChangePassword({ email, onClose }) {
  const { push } = useToast();
  const [pw, setPw] = useState("");
  const [again, setAgain] = useState("");
  const [tried, setTried] = useState(false);
  const gate = useReviewGate(NOTE_DOWN_SECONDS);
  const problem = problemWith(pw, again);

  const save = useMutation({
    mutationFn: async () => (await api.post("/auth/change-password", { new_password: pw })).data,
    onSuccess: () => { push("Password changed. Use the new one next time you sign in.", "success"); onClose(); },
    onError: (e) => { push(apiError(e), "error"); gate.reset(); },
  });

  // Escape closes it (not while it is saving)
  useEffect(() => {
    const esc = (e) => { if (e.key === "Escape" && !save.isPending) onClose(); };
    document.addEventListener("keydown", esc);
    return () => document.removeEventListener("keydown", esc);
  }, [onClose, save.isPending]);

  const proceed = () => {
    setTried(true);
    if (!problem) gate.start();
  };

  return createPortal(
    <div className="overlay center">
      <div className="modal modal-confirm" role="dialog" aria-modal="true" aria-labelledby="change-pw-title">
        <header>
          <h3 id="change-pw-title" style={{ margin: 0 }}>Reset password</h3>
          <button type="button" className="close" onClick={onClose} disabled={save.isPending} aria-label="Close"><X size={18} strokeWidth={2} /></button>
        </header>
        <div className="body">
          <p className="muted" style={{ marginTop: 0 }}>
            Choose a new password for signing in{email ? <> as <b>{email}</b></> : null}.
          </p>
          <PasswordBox label="New password" value={pw} onChange={setPw} readOnly={gate.reviewing} autoFocus />
          <PasswordBox label="Confirm new password" value={again} onChange={setAgain} readOnly={gate.reviewing} />
          {tried && problem
            ? <div className="field-error" role="alert">{problem}</div>
            : !gate.reviewing && <span className="hint">At least 8 characters, mixing upper and lower case letters and numbers.</span>}
          {gate.reviewing && (
            <div className="review-note pw-note" role="status">
              <TriangleAlert size={18} aria-hidden="true" />
              <span>
                <b>Please note down this password somewhere safe.</b> You'll need it the next time you sign in,
                and it can't be shown to you again.
              </span>
            </div>
          )}
        </div>
        <footer className="row" style={{ justifyContent: "flex-end" }}>
          <button type="button" className="btn btn-ghost" onClick={onClose} disabled={save.isPending}>Cancel</button>
          <button type="button" className="btn btn-primary"
            onClick={() => (gate.reviewing ? save.mutate() : proceed())}
            disabled={save.isPending || (gate.reviewing && !gate.ready)}>
            {reviewLabel(gate, { busy: save.isPending, busyText: "Saving…" })}
          </button>
        </footer>
      </div>
    </div>,
    document.body,
  );
}
