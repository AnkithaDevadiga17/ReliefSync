import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { useAuth } from "../context/AuthContext";
import { apiRequest } from "../services/api";

const TYPE_LABEL = {
  new_application: "Application",
  new_disaster: "Disaster",
  new_volunteer: "New volunteer",
  verification_flag: "Verification flag",
  duplicate_document: "Possible duplicate",
  volunteer_approved: "Approved",
  volunteer_rejected: "Not approved",
  volunteer_resubmission: "Resubmission",
};

export default function NotificationBell() {
  const { user } = useAuth();
  const [items, setItems] = useState([]);
  const [unread, setUnread] = useState(0);
  const [open, setOpen] = useState(false);
  const [error, setError] = useState("");
  const boxRef = useRef(null);
  const navigate = useNavigate();
  const role = String(user?.role || "").toLowerCase();
  const notificationsPath = role === "admin"
    ? "/notifications"
    : role === "volunteer"
      ? "/volunteer-verifications/my-notifications"
      : "/volunteer-verifications/notifications";
  const readPath = role === "admin"
    ? "/notifications/read"
    : role === "volunteer"
      ? "/volunteer-verifications/my-notifications/read"
      : "/volunteer-verifications/notifications/read";

  const load = useCallback(async () => {
    try {
      setError("");
      const r = await apiRequest(notificationsPath);
      setItems(r.data || []);
      setUnread(Number(r.unread || 0));
    } catch (err) {
      setError(err.message || "Unable to load notifications.");
    }
  }, [notificationsPath]);

  useEffect(() => {
    const initialLoad = window.setTimeout(load, 0);
    const timer = setInterval(load, 60000);
    return () => {
      window.clearTimeout(initialLoad);
      clearInterval(timer);
    };
  }, [load]);

  useEffect(() => {
    const close = (e) => { if (boxRef.current && !boxRef.current.contains(e.target)) setOpen(false); };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, []);

  const toggle = () => { setOpen((v) => !v); if (!open) load(); };
  const openItem = async (item) => {
    try {
      await apiRequest(readPath, {
        method: "POST",
        body: JSON.stringify({ ids: [item.notification_id] }),
      });
    } catch (err) {
      setError(err.message || "Unable to mark the notification as read.");
    }
    setOpen(false);
    load();
    if (item.link) navigate(item.link);
  };
  const readAll = async () => {
    try {
      await apiRequest(readPath, { method: "POST", body: JSON.stringify({}) });
    } catch (err) {
      setError(err.message || "Unable to mark notifications as read.");
    }
    load();
  };

  return (
    <div className="rs-bell-wrap" ref={boxRef}>
      <button type="button" className="rs-bell" onClick={toggle} aria-label={`Notifications, ${unread} unread`} aria-expanded={open}>
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.7 21a2 2 0 0 1-3.4 0"/></svg>
        {unread > 0 && <span className="rs-bell-count">{unread > 99 ? "99+" : unread}</span>}
      </button>
      {open && (
        <div className="rs-bell-panel" role="region" aria-label="Notifications">
          <div className="rs-bell-head"><strong>Notifications</strong>{unread > 0 && <button type="button" onClick={readAll}>Mark all read</button>}</div>
          {error && <p className="rs-bell-error" role="alert">{error}</p>}
          {items.length === 0 && <p className="rs-bell-empty">Nothing new yet.</p>}
          <ul>
            {items.map((item) => (
              <li key={item.notification_id} className={item.is_read ? "" : "is-unread"}>
                <button type="button" onClick={() => openItem(item)}>
                  <span className="rs-bell-type">{TYPE_LABEL[item.notif_type] || "Update"}</span>
                  <strong>{item.title}</strong>
                  {item.message && <small>{item.message}</small>}
                  <small>{new Date(item.created_at).toLocaleString("en-IN")}</small>
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
