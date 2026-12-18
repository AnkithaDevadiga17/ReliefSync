import { useEffect, useState } from "react";
import { apiRequest } from "../services/api";
import "./AdminContactCard.css";

// Public "who to contact" box. The details are edited by the admin in
// User Management > Public admin contact, so nothing is hard-coded here.
export default function AdminContactCard({ heading = "Need access or help?", compact = false }) {
  const [contact, setContact] = useState(null);

  useEffect(() => {
    let alive = true;
    apiRequest("/public/contact")
      .then((r) => { if (alive) setContact(r.data || null); })
      .catch(() => { if (alive) setContact(null); });
    return () => { alive = false; };
  }, []);

  const rows = contact ? [
    ["Office", contact.contact_name],
    ["Designation", contact.contact_designation],
    ["Phone", contact.contact_phone],
    ["Email", contact.contact_email],
    ["Hours", contact.contact_hours]
  ].filter(([, v]) => v) : [];
  if (!rows.length) return null;

  return (
    <aside className={`admin-contact${compact ? " admin-contact-compact" : ""}`} aria-label="Administrator contact">
      <h3>{heading}</h3>
      <p>Coordinators and NGOs can also be appointed directly by the administrator. Contact the office below, then apply with proof of your authority.</p>
      <dl>
        {rows.map(([label, value]) => (
          <div key={label}><dt>{label}</dt><dd>{label === "Phone" ? <a href={`tel:${value.replace(/[^+\d]/g, "")}`}>{value}</a> : label === "Email" ? <a href={`mailto:${value}`}>{value}</a> : value}</dd></div>
        ))}
      </dl>
    </aside>
  );
}
