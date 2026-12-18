import { useCallback, useEffect, useState } from "react";
import { apiRequest } from "../../services/api";
import { PageHeader, SectionCard, StatusBadge } from "../../components/ModuleUI";
import "./VolunteerShelterReports.css";

const SLOT_TEXT = {
  open: "Open",
  yours_pending: "Submitted - waiting for approval",
  yours_verified: "Submitted and approved",
  taken: "Already reported by someone else",
};

function label(value) {
  return String(value || "").replaceAll("_", " ").replace(/\b\w/g, (c) => c.toUpperCase());
}

function when(value) {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString("en-IN");
}

function OccupancyBar({ occupied, capacity }) {
  const percent = capacity > 0 ? Math.min(100, Math.round((occupied / capacity) * 100)) : 0;
  const tone = percent >= 90 ? "high" : percent >= 75 ? "mid" : "low";
  return (
    <div className="vsr-bar" role="img" aria-label={`${percent}% occupied`}>
      <div className={`vsr-bar-fill ${tone}`} style={{ width: `${percent}%` }} />
    </div>
  );
}

function ShelterCard({ shelter, onSubmitted }) {
  const openShifts = shelter.slots.filter((slot) => slot.state === "open");
  const [form, setForm] = useState({
    reporting_shift: openShifts[0]?.shift || "",
    current_occupancy: "",
    new_arrivals: "0",
    departures: "0",
    remarks: "",
  });
  const [errors, setErrors] = useState({});
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState({ type: "", text: "" });

  const percent = shelter.capacity > 0
    ? Math.round((shelter.occupied_count / shelter.capacity) * 100)
    : 0;

  function change(event) {
    setForm({ ...form, [event.target.name]: event.target.value });
    setErrors({ ...errors, [event.target.name]: "" });
  }

  function validate() {
    const found = {};
    const whole = (value) => /^\d+$/.test(String(value).trim());
    if (!form.reporting_shift) found.reporting_shift = "Choose the shift you are reporting for.";
    if (!whole(form.current_occupancy)) {
      found.current_occupancy = "Enter the number of people now in the shelter (0 or more).";
    } else if (Number(form.current_occupancy) > shelter.capacity) {
      found.current_occupancy = `This shelter holds at most ${shelter.capacity} people. Tell your coordinator if more are staying.`;
    }
    if (!whole(form.new_arrivals)) found.new_arrivals = "Enter 0 or more.";
    if (!whole(form.departures)) found.departures = "Enter 0 or more.";
    if (form.remarks.length > 500) found.remarks = "Keep remarks under 500 characters.";
    setErrors(found);
    return Object.keys(found).length === 0;
  }

  async function submit(event) {
    event.preventDefault();
    setMessage({ type: "", text: "" });
    if (!validate()) return;
    const ok = window.confirm(
      `Send this report?\n\n${shelter.shelter_name}\nPeople in shelter now: ${form.current_occupancy}\n\nYou cannot edit it after sending.`,
    );
    if (!ok) return;

    try {
      setSaving(true);
      const response = await apiRequest("/volunteer/occupancy-reports", {
        method: "POST",
        body: JSON.stringify({
          assignment_id: shelter.assignment_id,
          reporting_shift: form.reporting_shift,
          current_occupancy: Number(form.current_occupancy),
          new_arrivals: Number(form.new_arrivals),
          departures: Number(form.departures),
          remarks: form.remarks.trim() || null,
        }),
      });
      setMessage({ type: "success", text: response.message });
      setForm({ ...form, current_occupancy: "", new_arrivals: "0", departures: "0", remarks: "" });
      onSubmitted();
    } catch (err) {
      setMessage({ type: "error", text: err.message || "Could not send the report. Check your connection and try again." });
    } finally {
      setSaving(false);
    }
  }

  return (
    <SectionCard>
      <div className="vsr-card-head">
        <div>
          <h2>{shelter.shelter_name}</h2>
          <p>{shelter.disaster_type} · {shelter.area_name || "—"}</p>
        </div>
        <StatusBadge status={label(shelter.shelter_status)} />
      </div>

      <dl className="vsr-facts">
        <div><dt>Capacity</dt><dd>{shelter.capacity}</dd></div>
        <div><dt>Official occupancy</dt><dd>{shelter.occupied_count} ({percent}%)</dd></div>
        <div><dt>Available</dt><dd>{shelter.available}</dd></div>
        <div>
          <dt>Source of the number</dt>
          <dd>{shelter.occupancy_source === "volunteer_report" ? `Approved report, ${when(shelter.occupancy_verified_at)}` : "Entered manually"}</dd>
        </div>
      </dl>
      <OccupancyBar occupied={shelter.occupied_count} capacity={shelter.capacity} />

      <h3 className="vsr-subhead">Today's reports ({shelter.slots.length === 1 ? `${label(shelter.slots[0].shift)} shift` : "by shift"})</h3>
      <ul className="vsr-slots">
        {shelter.slots.map((slot) => (
          <li key={slot.shift}><strong>{label(slot.shift)}:</strong> {SLOT_TEXT[slot.state]}</li>
        ))}
      </ul>

      {!shelter.can_report && (
        <p className="vsr-note">This shelter or disaster is closed, so reports are paused.</p>
      )}

      {shelter.can_report && openShifts.length === 0 && (
        <p className="vsr-note">Every shift you can report today is already covered. Come back tomorrow.</p>
      )}

      {shelter.can_report && openShifts.length > 0 && (
        <form className="vsr-form" onSubmit={submit} noValidate>
          {openShifts.length > 1 && (
            <label>
              Shift
              <select name="reporting_shift" value={form.reporting_shift} onChange={change}>
                {openShifts.map((slot) => <option key={slot.shift} value={slot.shift}>{label(slot.shift)}</option>)}
              </select>
              {errors.reporting_shift && <span className="vsr-error">{errors.reporting_shift}</span>}
            </label>
          )}
          <label>
            People in the shelter now *
            <input name="current_occupancy" inputMode="numeric" value={form.current_occupancy} onChange={change} placeholder="Total headcount" />
            {errors.current_occupancy && <span className="vsr-error">{errors.current_occupancy}</span>}
          </label>
          <label>
            New arrivals this shift
            <input name="new_arrivals" inputMode="numeric" value={form.new_arrivals} onChange={change} />
            {errors.new_arrivals && <span className="vsr-error">{errors.new_arrivals}</span>}
          </label>
          <label>
            Departures this shift
            <input name="departures" inputMode="numeric" value={form.departures} onChange={change} />
            {errors.departures && <span className="vsr-error">{errors.departures}</span>}
          </label>
          <label className="vsr-wide">
            Remarks (optional)
            <textarea name="remarks" rows="2" value={form.remarks} onChange={change} maxLength={500} />
            {errors.remarks && <span className="vsr-error">{errors.remarks}</span>}
          </label>
          <div className="vsr-wide">
            <button type="submit" className="module-primary-button" disabled={saving}>
              {saving ? "Sending…" : "Send report"}
            </button>
            <small className="vsr-hint">Enter only totals. Do not write names of people. The number updates the shelter after your coordinator approves it.</small>
          </div>
          {message.text && <p className={`vsr-message ${message.type}`}>{message.text}</p>}
        </form>
      )}
    </SectionCard>
  );
}

export default function VolunteerShelterReports() {
  const [shelters, setShelters] = useState([]);
  const [reports, setReports] = useState([]);
  const [reportDate, setReportDate] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const load = useCallback(async () => {
    try {
      setError("");
      const [mine, history] = await Promise.all([
        apiRequest("/volunteer/my-shelters"),
        apiRequest("/volunteer/occupancy-reports"),
      ]);
      setShelters(mine.shelters || []);
      setReportDate(mine.report_date || "");
      setReports(history.reports || []);
    } catch (err) {
      setError(err.message || "Unable to load your shelter assignments.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(load, 0);
    return () => window.clearTimeout(timer);
  }, [load]);

  return (
    <div className="vsr-page">
      <PageHeader
        title="My shelter reports"
        description={`Report how many people are in the shelter you are assigned to.${reportDate ? ` Today is ${reportDate}.` : ""}`}
      />

      {error && <p className="vsr-message error">{error}</p>}
      {loading && <p>Loading your assignments…</p>}

      {!loading && !error && shelters.length === 0 && (
        <SectionCard>
          <p className="vsr-note">
            You are not assigned to report for a shelter yet. Your coordinator can assign you from Volunteer management.
          </p>
        </SectionCard>
      )}

      {shelters.map((shelter) => (
        <ShelterCard key={shelter.assignment_id} shelter={shelter} onSubmitted={load} />
      ))}

      <SectionCard title="My recent reports">
        {reports.length === 0 ? (
          <p className="vsr-note">No reports sent yet.</p>
        ) : (
          <div className="module-table-wrap">
            <table className="module-table">
              <thead>
                <tr><th>Sent</th><th>Shelter</th><th>Shift</th><th>People</th><th>Status</th><th>Coordinator note</th></tr>
              </thead>
              <tbody>
                {reports.map((report) => (
                  <tr key={report.report_id}>
                    <td>{when(report.submitted_at)}</td>
                    <td>{report.shelter_name}</td>
                    <td>{label(report.reporting_shift)}</td>
                    <td>{report.current_occupancy}</td>
                    <td><StatusBadge status={report.status === "verified" ? "Approved" : label(report.status)} /></td>
                    <td>{report.review_remarks || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </SectionCard>
    </div>
  );
}
