import { useCallback, useEffect, useState } from "react";
import { apiRequest } from "../../services/api";
import { PageHeader, SectionCard, StatGrid, StatCard, StatusBadge } from "../../components/ModuleUI";
import "./OccupancyReports.css";

const TABS = [
  ["pending", "Waiting for review"],
  ["verified", "Approved"],
  ["rejected", "Rejected"],
];

function label(value) {
  return String(value || "").replaceAll("_", " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

function when(value) {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString("en-IN");
}

function Consistency({ report }) {
  if (report.difference === null || report.difference === undefined) return null;
  if (report.difference === 0) {
    return <small className="or-ok">Matches {report.previous_occupancy} + arrivals − departures</small>;
  }
  return (
    <small className="or-warn">
      Arrivals and departures would give {report.expected_occupancy}; the volunteer counted {report.current_occupancy}. Check before approving.
    </small>
  );
}

function ReportRow({ report, canAct, busy, onApprove, onReject }) {
  const [open, setOpen] = useState(false);
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");
  const [detail, setDetail] = useState(null);

  async function toggle() {
    const next = !open;
    setOpen(next);
    if (next && !detail) {
      try {
        const response = await apiRequest(`/occupancy-reports/${report.report_id}`);
        setDetail(response);
      } catch {
        setDetail({ history: [] });
      }
    }
  }

  return (
    <>
      <tr>
        <td>
          <strong>{report.shelter_name}</strong>
          <small className="or-sub">{report.area_name} · {report.disaster_type} #{report.disaster_id}</small>
        </td>
        <td>{report.volunteer_name}</td>
        <td>{label(report.reporting_shift)}<small className="or-sub">{report.report_date}</small></td>
        <td>
          <strong>{report.current_occupancy}</strong> / {report.capacity}
          <small className="or-sub">Official then: {report.previous_occupancy ?? "—"}</small>
        </td>
        <td>+{report.new_arrivals} / −{report.departures}</td>
        <td>{when(report.submitted_at)}</td>
        <td><StatusBadge status={report.status === "verified" ? "Approved" : label(report.status)} /></td>
        <td className="or-actions">
          <button type="button" className="or-link" onClick={toggle}>{open ? "Hide" : "Details"}</button>
          {canAct && report.status === "pending" && !rejecting && (
            <>
              <button type="button" className="or-approve" disabled={busy} onClick={() => onApprove(report)}>Approve</button>
              <button type="button" className="or-reject" disabled={busy} onClick={() => setRejecting(true)}>Reject</button>
            </>
          )}
        </td>
      </tr>
      {rejecting && (
        <tr className="or-detail">
          <td colSpan={8}>
            <label className="or-reason">
              Reason for rejecting (the volunteer will see this)
              <textarea rows="2" value={reason} onChange={(e) => setReason(e.target.value)} maxLength={500} />
            </label>
            <div className="or-actions">
              <button type="button" className="or-reject" disabled={busy || reason.trim().length < 3}
                onClick={() => onReject(report, reason.trim())}>Confirm rejection</button>
              <button type="button" className="or-link" onClick={() => { setRejecting(false); setReason(""); }}>Cancel</button>
            </div>
          </td>
        </tr>
      )}
      {open && (
        <tr className="or-detail">
          <td colSpan={8}>
            <Consistency report={report} />
            {report.remarks && <p><strong>Volunteer remarks:</strong> {report.remarks}</p>}
            {report.review_remarks && <p><strong>Reviewer note:</strong> {report.review_remarks}</p>}
            {report.status === "verified" && (
              <p>Official occupancy changed from {report.official_before} to {report.official_after}.</p>
            )}
            <strong>History</strong>
            <ul>
              {(detail?.history || []).map((item, index) => (
                <li key={index}>{when(item.created_at)} - {label(item.action)} by {item.user_name || "—"}{item.remarks ? ` (${item.remarks})` : ""}</li>
              ))}
              {detail && detail.history.length === 0 && <li>No history found.</li>}
              {!detail && <li>Loading…</li>}
            </ul>
          </td>
        </tr>
      )}
    </>
  );
}

export default function OccupancyReports() {
  const [status, setStatus] = useState("pending");
  const [reports, setReports] = useState([]);
  const [counts, setCounts] = useState({ pending: 0, verified: 0, rejected: 0 });
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const load = useCallback(async (which) => {
    try {
      setError("");
      const response = await apiRequest(`/occupancy-reports?status=${which}`);
      setReports(response.reports || []);
      // Counts come from the whole scoped list, not just this tab.
      const all = await apiRequest("/occupancy-reports");
      setCounts(all.counts || { pending: 0, verified: 0, rejected: 0 });
    } catch (err) {
      setError(err.message || "Unable to load occupancy reports.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => load(status), 0);
    return () => window.clearTimeout(timer);
  }, [status, load]);

  async function review(report, decision, remarks) {
    setBusy(true);
    setNotice("");
    setError("");
    try {
      const response = await apiRequest(`/occupancy-reports/${report.report_id}/review`, {
        method: "PUT",
        body: JSON.stringify({ decision, remarks: remarks || null }),
      });
      setNotice(response.message);
      await load(status);
    } catch (err) {
      setError(err.message || "Could not save your decision.");
    } finally {
      setBusy(false);
    }
  }

  function approve(report) {
    const ok = window.confirm(
      `Approve this report?\n\n${report.shelter_name}\nOfficial occupancy will change from ${report.official_occupancy} to ${report.current_occupancy}.`,
    );
    if (ok) review(report, "approve");
  }

  return (
    <div className="or-page">
      <PageHeader
        title="Shelter occupancy reports"
        description="Volunteers send headcounts for their shelters. Approving a report replaces the shelter's official occupancy with that number. Rejected or waiting reports change nothing."
      />

      <StatGrid>
        <StatCard label="Waiting for review" value={counts.pending} />
        <StatCard label="Approved" value={counts.verified} />
        <StatCard label="Rejected" value={counts.rejected} />
      </StatGrid>

      {error && <p className="or-message error">{error}</p>}
      {notice && <p className="or-message success">{notice}</p>}

      <SectionCard>
        <div className="or-tabs" role="tablist">
          {TABS.map(([key, text]) => (
            <button key={key} type="button" role="tab" aria-selected={status === key}
              className={status === key ? "active" : ""} onClick={() => { setLoading(true); setStatus(key); }}>
              {text} ({counts[key]})
            </button>
          ))}
        </div>

        {loading ? <p>Loading reports…</p> : (
          <div className="module-table-wrap">
            <table className="module-table">
              <thead>
                <tr>
                  <th>Shelter</th><th>Volunteer</th><th>Shift</th><th>Reported / capacity</th>
                  <th>Arrivals / departures</th><th>Sent</th><th>Status</th><th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {reports.length === 0 ? (
                  <tr><td colSpan={8} className="module-empty-cell">No reports in this list.</td></tr>
                ) : reports.map((report) => (
                  <ReportRow key={report.report_id} report={report} canAct busy={busy}
                    onApprove={approve} onReject={(r, reason) => review(r, "reject", reason)} />
                ))}
              </tbody>
            </table>
          </div>
        )}
      </SectionCard>
    </div>
  );
}
