/* Signed in with a one-time password (a new login, or one an admin or
   coordinator reset): before anything else, a password of their own - one
   they can type on their phone - instead of the random one they were given.
   (App.jsx Protected; the server clears must_change_password on the change.) */
import { useState } from "react";
import { TriangleAlert } from "lucide-react";
import api, { apiError } from "../lib/api";
import { useAuth } from "../lib/auth";
import { PasswordBox, problemWith } from "./ChangePassword";

export default function ChooseOwnPassword() {
  const { user, logout, refreshMe } = useAuth();
  const [pw, setPw] = useState("");
  const [again, setAgain] = useState("");
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const problem = problemWith(pw, again);

  const save = async (e) => {
    e.preventDefault();
    setTried(true);
    setErr("");
    if (problem) return;
    setBusy(true);
    try {
      await api.post("/auth/change-password", { new_password: pw });
      await refreshMe();   // the flag is off now: on to the portal
    } catch (e2) {
      setErr(apiError(e2));
      setBusy(false);
    }
  };

  return (
    <div className="auth-wrap">
      <div className="card auth-card">
        <div className="auth-logo">Abhiyudhya</div>
        <h2 style={{ textAlign: "center", marginBottom: 2 }}>Choose your own password</h2>
        <p className="muted" style={{ textAlign: "center", marginTop: 0, fontSize: ".85rem" }}>
          You signed in{user?.email ? <> as <b>{user.email}</b></> : null} with a one-time password.
          Choose one of your own to carry on.
        </p>
        <form onSubmit={save} style={{ marginTop: "1.2rem" }}>
          <PasswordBox label="New password" value={pw} onChange={setPw} readOnly={busy} autoFocus />
          <PasswordBox label="Confirm new password" value={again} onChange={setAgain} readOnly={busy} />
          {tried && problem
            ? <div className="field-error" role="alert" style={{ textAlign: "left" }}>{problem}</div>
            : <p className="hint" style={{ textAlign: "left", marginTop: "-.4rem" }}>At least 8 characters, mixing upper and lower case letters and numbers.</p>}
          <div className="review-note pw-note" role="note" style={{ textAlign: "left", margin: ".8rem 0" }}>
            <TriangleAlert size={18} aria-hidden="true" />
            <span><b>Note it down somewhere safe.</b> You'll need it every time you sign in.</span>
          </div>
          {err && <div className="field-error" role="alert" style={{ marginBottom: ".6rem" }}>{err}</div>}
          <button className="btn btn-primary btn-block" disabled={busy}>{busy ? "Saving…" : "Save and continue"}</button>
        </form>
        <button type="button" className="btn btn-ghost btn-sm" style={{ marginTop: ".8rem" }} onClick={logout} disabled={busy}>
          Sign out
        </button>
      </div>
    </div>
  );
}
