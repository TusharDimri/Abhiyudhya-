/* The Notifications page: every notification this user has had, newest
   first. Clicking one marks it read and opens the page to act on. */
import { useState } from "react";
import Icon, { CategoryIcon } from "./Icon";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { openLink, opensAsPopup, timeAgo, useMarkRead, useMyNotifications } from "../lib/notifications";
import RemarkPopup from "./RemarkPopup";

export default function MyNotifications() {
  const [page, setPage] = useState(1);
  const [unreadOnly, setUnreadOnly] = useState(false);
  const navigate = useNavigate();
  const q = useMyNotifications({ page, pageSize: 15, unread: unreadOnly });
  const mark = useMarkRead();
  const items = q.data?.data || [];
  const pg = q.data?.pagination || { page: 1, pages: 1, total: 0 };

  const [remark, setRemark] = useState(null);     // a remark opens here, as a popup
  const pick = (n) => {
    if (!n.is_read) mark.one.mutate(n.id);
    if (opensAsPopup(n)) setRemark(n);
    else openLink(n.link, navigate);
  };

  return (
    <div className="stack" style={{ gap: "1rem" }}>
      <div className="page-head">
        <div>
          <div className="crumb">Updates</div>
          <h1><span className="page-ico"><Icon name="notifications" size={20} /></span>Notifications</h1>
        </div>
        <div className="page-actions">
          {(q.data?.unread || 0) > 0 && (
            <button className="btn btn-ghost" onClick={() => mark.all.mutate()} disabled={mark.all.isPending}>Mark all as read</button>
          )}
        </div>
      </div>

      <div className="seg notif-seg" role="group" aria-label="Show">
        <button type="button" className={!unreadOnly ? "on" : ""} onClick={() => { setUnreadOnly(false); setPage(1); }}>All</button>
        <button type="button" className={unreadOnly ? "on" : ""} onClick={() => { setUnreadOnly(true); setPage(1); }}>
          Unread{q.data?.unread ? ` (${q.data.unread})` : ""}
        </button>
      </div>

      <div className="card notif-list">
        {q.isLoading && Array.from({ length: 4 }).map((_, i) => (
          <div key={i} className="bell-item" aria-hidden="true">
            <div className="skeleton" style={{ width: "55%", height: 13 }} />
            <div className="skeleton" style={{ width: "85%", height: 11, marginTop: 6 }} />
          </div>
        ))}
        {q.isSuccess && items.length === 0 && (
          <div className="bell-empty muted">{unreadOnly ? "Nothing unread." : "No notifications yet."}</div>
        )}
        {items.map((n) => (
          <button type="button" key={n.id} className={`bell-item ${n.is_read ? "" : "unread"}`} onClick={() => pick(n)}>
            <span className="bell-ico"><CategoryIcon category={n.category} /></span>
            <span className="bell-text">
              <span className="bell-title">{n.title}</span>
              {n.body && <span className="bell-body">{n.body}</span>}
              <span className="bell-time">{timeAgo(n.created_at)}</span>
            </span>
            {!n.is_read && <span className="bell-dot" aria-label="unread" />}
          </button>
        ))}
      </div>

      <div className="pager">
        <span className="info">{pg.total} notification{pg.total === 1 ? "" : "s"}</span>
        <button className="btn btn-ghost btn-sm" disabled={pg.page <= 1} onClick={() => setPage((p) => p - 1)}><ChevronLeft size={15} /> Prev</button>
        <span className="page-num">Page {pg.page} / {pg.pages || 1}</span>
        <button className="btn btn-ghost btn-sm" disabled={pg.page >= (pg.pages || 1)} onClick={() => setPage((p) => p + 1)}>Next <ChevronRight size={15} /></button>
      </div>
      {remark && <RemarkPopup notice={remark} onClose={() => setRemark(null)} />}
    </div>
  );
}
