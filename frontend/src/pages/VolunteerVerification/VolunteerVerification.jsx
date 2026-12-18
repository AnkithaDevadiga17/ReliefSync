import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { apiFetch, apiRequest, API_BASE_URL } from "../../services/api";
import { StatusBadge } from "../../components/ModuleUI";
import "./VolunteerVerification.css";

function formatDate(value) {
  if (!value) return "—";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString("en-IN");
}

function label(value) {
  return String(value || "—").replaceAll("_", " ").replace(/\b\w/g, (letter) => letter.toUpperCase());
}

export default function VolunteerVerification({ exceptions = false }) {
  const { volunteerId } = useParams();
  const navigate = useNavigate();
  const [applications, setApplications] = useState([]);
  const [application, setApplication] = useState(null);
  const [documentPreview, setDocumentPreview] = useState(null);
  const [remarks, setRemarks] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const loadQueue = useCallback(async () => {
    try {
      setLoading(true);
      setError("");
      const response = await apiRequest(
        exceptions ? "/volunteer-verifications/exceptions" : "/volunteer-verifications/queue",
      );
      setApplications(response.data || []);
    } catch (err) {
      setError(err.message || "Unable to load volunteer applications.");
    } finally {
      setLoading(false);
    }
  }, [exceptions]);

  const loadApplication = useCallback(async () => {
    try {
      setLoading(true);
      setError("");
      const response = await apiRequest(`/volunteer-verifications/${volunteerId}`);
      setApplication(response.data);
      setRemarks(response.data.reviewer_remarks || "");
    } catch (err) {
      setError(err.message || "Unable to load verification details.");
    } finally {
      setLoading(false);
    }
  }, [volunteerId]);

  useEffect(() => {
    let timer;
    if (exceptions || !volunteerId) {
      timer = window.setTimeout(loadQueue, 0);
    } else {
      timer = window.setTimeout(loadApplication, 0);
    }
    return () => window.clearTimeout(timer);
  }, [exceptions, volunteerId, loadApplication, loadQueue]);

  useEffect(() => {
    let active = true;
    let objectUrl = "";
    async function loadDocument() {
      if (!application?.document_id) {
        return;
      }
      try {
        const response = await apiFetch(
          `${API_BASE_URL}/volunteer-verifications/${application.volunteer_id}/document`,
        );
        if (!response.ok) {
          const result = await response.json().catch(() => ({}));
          throw new Error(result.message || "Unable to open the identity document.");
        }
        objectUrl = URL.createObjectURL(await response.blob());
        if (active) {
          setDocumentPreview({
            documentId: application.document_id,
            url: objectUrl,
          });
        }
      } catch (err) {
        if (active) setError(err.message || "Unable to open the identity document.");
      }
    }
    loadDocument();
    return () => {
      active = false;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [application]);

  const previewUrl = documentPreview && application
    && documentPreview.documentId === application.document_id
    ? documentPreview.url
    : "";

  async function decide(action) {
    if ((action === "reject" || action === "request_resubmission") && !remarks.trim()) {
      setError(action === "reject" ? "Remarks are required when rejecting an application." : "Explain what document must be resubmitted.");
      return;
    }
    try {
      setSaving(true);
      setError("");
      setNotice("");
      const response = await apiRequest(
        `/volunteer-verifications/${volunteerId}/decision`,
        {
          method: "POST",
          body: JSON.stringify({ action, remarks: remarks.trim() }),
        },
      );
      setNotice(response.message);
      navigate("/volunteer-verifications", { replace: true });
    } catch (err) {
      setError(err.message || "Unable to save the decision.");
    } finally {
      setSaving(false);
    }
  }

  if (exceptions || !volunteerId) {
    return (
      <main className="verification-page">
        <header className="verification-heading">
          <div>
            <p className="verification-eyebrow">{exceptions ? "AREA ASSIGNMENT" : "COORDINATOR WORKSPACE"}</p>
            <h1>{exceptions ? "Unassigned volunteer applications" : "Volunteer verification queue"}</h1>
            <p>{exceptions
              ? "These applications have no active coordinator assigned to their exact disaster area. Assign an authorized coordinator in User Management; they will then appear in that coordinator’s queue."
              : "Review identity documents only for applications in your assigned disaster and affected areas."}</p>
            {exceptions && <Link className="verification-back" to="/users">Open User Management</Link>}
          </div>
        </header>
        {error && <div className="verification-alert error" role="alert">{error}</div>}
        {notice && <div className="verification-alert success" role="status">{notice}</div>}
        {loading ? <div className="verification-card">Loading applications…</div> : (
          <section className="verification-list" aria-label="Volunteer applications">
            {applications.length === 0 && <div className="verification-card">No applications need review.</div>}
            {applications.map((item) => (
              <article className="verification-list-item" key={item.volunteer_id}>
                <div>
                  <h2>{item.full_name}</h2>
                  <p>{item.area_name || "Area unavailable"}{item.district ? `, ${item.district}` : ""}</p>
                  <small>Submitted {formatDate(item.registered_at)}</small>
                </div>
                <div className="verification-list-status">
                  <StatusBadge status={label(item.verification_status)} />
                  {!exceptions && <Link to={`/volunteer-verifications/${item.volunteer_id}`}>Review application</Link>}
                </div>
              </article>
            ))}
          </section>
        )}
      </main>
    );
  }

  return (
    <main className="verification-page">
      <Link className="verification-back" to="/volunteer-verifications">← Back to verification queue</Link>
      <header className="verification-heading">
        <div>
          <p className="verification-eyebrow">VOLUNTEER REVIEW</p>
          <h1>{application?.full_name || "Verification details"}</h1>
          <p>Automated document checks support review; they do not prove that an identity document is genuine.</p>
        </div>
        {application && <StatusBadge status={label(application.verification_status)} />}
      </header>
      {error && <div className="verification-alert error" role="alert">{error}</div>}
      {notice && <div className="verification-alert success" role="status">{notice}</div>}
      {loading ? <div className="verification-card">Loading verification details…</div> : application && (
        <>
          <section className="verification-grid">
            <article className="verification-card">
              <h2>Volunteer and area</h2>
              <dl>
                <dt>Full name</dt><dd>{application.full_name}</dd>
                <dt>Phone</dt><dd>{application.phone || "—"}</dd>
                <dt>Email</dt><dd>{application.email || "—"}</dd>
                <dt>Address</dt><dd>{application.address || "—"}</dd>
                <dt>Disaster</dt><dd>{(application.disasters || []).map((item) => `${item.disaster_type} #${item.disaster_id}`).join(", ") || "No linked disaster"}</dd>
                <dt>Affected area</dt><dd>{[application.area_name, application.district, application.state].filter(Boolean).join(", ") || "—"}</dd>
                <dt>Submitted</dt><dd>{formatDate(application.registered_at)}</dd>
                <dt>Skills</dt><dd>{application.skills || "—"}</dd>
                <dt>Availability</dt><dd>{label(application.availability)}</dd>
              </dl>
            </article>
            <article className="verification-card">
              <h2>Automated checks</h2>
              <dl>
                <dt>Document</dt><dd>{application.original_filename || "No document submitted"}</dd>
                <dt>OCR result</dt><dd>{label(application.ocr_status)}</dd>
                <dt>Readability</dt><dd>{label(application.readability)}</dd>
                <dt>Extracted name</dt><dd>{application.extracted_name || "Not detected"}</dd>
                <dt>Name comparison</dt><dd>{label(application.name_match)}</dd>
                <dt>Possible duplicate</dt><dd>{application.duplicate_document ? "Flagged for review" : "No match found"}</dd>
                <dt>Verification flags</dt><dd>{(application.verification_flags || []).map(label).join(", ") || "None"}</dd>
                {application.reviewer_remarks && <><dt>Previous reviewer remarks</dt><dd>{application.reviewer_remarks}</dd></>}
              </dl>
            </article>
          </section>

          <section className="verification-card verification-document">
            <h2>Identity document (restricted preview)</h2>
            {!application.document_id && <p>No identity document is available.</p>}
            {application.document_id && !previewUrl && <p>Loading protected document preview…</p>}
            {previewUrl && application.mime_type === "application/pdf" && (
              <iframe title="Identity document preview" src={previewUrl} />
            )}
            {previewUrl && application.mime_type?.startsWith("image/") && (
              <img src={previewUrl} alt="Uploaded identity document preview" />
            )}
          </section>

          <section className="verification-card">
            <h2>Reviewer decision</h2>
            <label className="verification-remarks">
              Reviewer remarks
              <textarea value={remarks} onChange={(event) => setRemarks(event.target.value)} maxLength={1000} rows={4} placeholder="Record the checks you completed or explain required changes." />
            </label>
            <div className="verification-actions">
              <button type="button" onClick={() => decide("approve")} disabled={saving}>Approve volunteer</button>
              <button type="button" className="reject" onClick={() => decide("reject")} disabled={saving}>Reject (remarks required)</button>
              <button type="button" className="secondary" onClick={() => decide("request_resubmission")} disabled={saving}>Request resubmission</button>
            </div>
            {saving && <p aria-live="polite">Saving review decision…</p>}
          </section>
        </>
      )}
    </main>
  );
}
