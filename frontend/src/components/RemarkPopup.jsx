/* An org admin's remark, opened from the trainer's notification (the bell or
   the Notifications page): who sent it, when, and the remark in full. Read,
   then closed with the cross - the only button. (A click beside it doesn't
   close it, so it isn't lost unread; Escape does, for the keyboard.) */
import { useEffect } from "react";
import { createPortal } from "react-dom";
import { X } from "lucide-react";

const asDate = (iso) => (iso ? new Date(iso.endsWith("Z") || iso.includes("+") ? iso : `${iso}Z`) : null);

export default function RemarkPopup({ notice, onClose }) {
  useEffect(() => {
    const esc = (e) => { if (e.key === "Escape") onClose(); };
    document.addEventListener("keydown", esc);
    return () => document.removeEventListener("keydown", esc);
  }, [onClose]);

  const when = asDate(notice.created_at);
  const date = when ? when.toLocaleDateString("en-GB") : "";
  const time = when ? when.toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" }) : "";

  return createPortal(
    <div className="overlay center remark-overlay">
      <div className="modal remark-popup" role="dialog" aria-modal="true" aria-labelledby="remark-popup-title">
        <header className="row" style={{ justifyContent: "space-between" }}>
          <h3 id="remark-popup-title" style={{ margin: 0 }}>{notice.title || "Remark"}</h3>
          <button type="button" className="close" onClick={onClose} aria-label="Close" autoFocus>
            <X size={18} strokeWidth={2} />
          </button>
        </header>
        <div className="body">
          {when && <p className="remark-when muted">{date} · {time}</p>}
          <p className="remark-text">{notice.body}</p>
        </div>
      </div>
    </div>,
    document.body,
  );
}
