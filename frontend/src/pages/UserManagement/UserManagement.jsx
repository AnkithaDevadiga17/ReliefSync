
import { useEffect, useRef, useState } from "react";
import { apiRequest, apiFetch, API_BASE_URL } from "../../services/api";
import "./UserManagement.css";

function UserManagement() {
  const [users, setUsers] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [showForm, setShowForm] = useState(false);
  const [submitting, setSubmitting] = useState(false);

  // Assigned scope (coordinator / NGO)
  const [scopeUser, setScopeUser] = useState(null);
  const [scopeRows, setScopeRows] = useState([]);
  const [scopeLoading, setScopeLoading] = useState(false);
  const [scopeSaving, setScopeSaving] = useState(false);

  // Registration approvals (Module 14)
  const [pending, setPending] = useState([]);
  const [disasters, setDisasters] = useState([]);
  const [selectedDisasterId, setSelectedDisasterId] = useState("");
  const [disasterAssignments, setDisasterAssignments] = useState([]);
  const [assignmentLoading, setAssignmentLoading] = useState(false);
  const [userRoleFilter, setUserRoleFilter] = useState("all");
  const [userStatusFilter, setUserStatusFilter] = useState("all");
  const [assignmentRoleFilter, setAssignmentRoleFilter] = useState("all");
  const [showContactForm, setShowContactForm] = useState(false);
  const [rejectReason, setRejectReason] = useState("");
  const [proofVerified, setProofVerified] = useState(false);
  const [verificationNotes, setVerificationNotes] = useState("");
  const [contact, setContact] = useState({ contact_name: "", contact_designation: "", contact_phone: "", contact_email: "", contact_hours: "" });
  const [contactSaving, setContactSaving] = useState(false);
  const [rejecting, setRejecting] = useState(false);
  const assignmentRequestId = useRef(0);

  const [form, setForm] = useState({
    full_name: "",
    email: "",
    password: "",
    role: "coordinator",
  });

  async function fetchUsers() {
    setLoading(true);
    setError("");

    try {
      const data = await apiRequest("/users");
      setUsers(data.users || []);
    } catch (err) {
      setError(err.message || "Unable to load users.");
    } finally {
      setLoading(false);
    }
  }

  async function fetchPending() {
    try {
      const data = await apiRequest("/users/pending");
      setPending(data.data || []);
    } catch (err) {
      setError(err.message || "Unable to load pending approvals.");
    }
  }

  useEffect(() => {
    let active = true;
    Promise.resolve().then(() => {
      if (!active) return;
      fetchUsers();
      fetchPending();
      apiRequest("/public/contact")
        .then((r) => {
          if (active) setContact((old) => ({ ...old, ...(r.data || {}) }));
        })
        .catch((err) => {
          if (active) setError(err.message || "Unable to load public contact details.");
        });
      apiRequest("/disasters")
        .then((r) => {
          if (active) setDisasters(r.data || []);
        })
        .catch((err) => {
          if (active) setError(err.message || "Unable to load disasters.");
        });
    });
    return () => {
      active = false;
    };
  }, []);

  // Free text now; the labels only translate values saved by the first version.
  const OLD_AUTHORITY = { ngo: "Registered NGO / organisation", panchayat: "Panchayat / village head", government_official: "Government official", other: "Other" };
  const authorityLabel = (value) => OLD_AUTHORITY[value] || value || "";

  const viewProof = async (user) => {
    try {
      const response = await apiFetch(`${API_BASE_URL}/users/${user.user_id}/proof`);
      if (!response.ok) throw new Error("The proof file could not be opened.");
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      if (/^(application\/pdf|image\/)/.test(blob.type)) {
        window.open(url, "_blank", "noopener");
      } else {
        const link = document.createElement("a");
        link.href = url;
        link.download = user.proof_original_name || "proof";
        link.click();
      }
    } catch (err) {
      setError(err.message || "The proof file could not be opened.");
    }
  };

  const saveContact = async (event) => {
    event.preventDefault();
    try {
      setContactSaving(true);
      setError("");
      const data = await apiRequest("/settings/contact", { method: "PUT", body: JSON.stringify(contact) });
      setMessage(data.message || "Contact details saved.");
      setShowContactForm(false);
    } catch (err) {
      setError(err.message || "Unable to save contact details.");
    } finally {
      setContactSaving(false);
    }
  };

  function handleChange(e) {
    setForm({
      ...form,
      [e.target.name]: e.target.value,
    });
  }

  async function handleCreateUser(e) {
    e.preventDefault();
    setError("");
    setMessage("");

    setSubmitting(true);

    try {
      const data = await apiRequest("/users", {
        method: "POST",
        body: JSON.stringify(form),
      });

      setMessage(data.message);
      setForm({
        full_name: "",
        email: "",
        password: "",
        role: "coordinator",
      });

      setShowForm(false);
      await fetchUsers();
    } catch (err) {
      setError(err.message || "Unable to create user.");
    } finally {
      setSubmitting(false);
    }
  }

  async function toggleStatus(user) {
    setError("");
    setMessage("");

    try {
      const data = await apiRequest(
        `/users/${user.user_id}/status`,
        {
          method: "PATCH",
          body: JSON.stringify({
            is_active: !user.is_active,
          }),
        }
      );

      setMessage(data.message);
      await fetchUsers();
      if (selectedDisasterId) {
        await loadDisasterAssignments(selectedDisasterId);
      }
    } catch (err) {
      setError(err.message || "Unable to update user status.");
    }
  }

  const activeUsers = users.filter(
    (user) => Boolean(user.is_active)
  ).length;

  const coordinators = users.filter(
    (user) => user.role === "coordinator"
  ).length;

  const ngos = users.filter(
    (user) => user.role === "ngo"
  ).length;

  // Display helpers (appearance only)
  const roleLabels = {
    admin: "Admin",
    coordinator: "Coordinator",
    ngo: "NGO",
    volunteer: "Volunteer",
  };

  function formatDate(value) {
    if (!value) return "-";
    const date = new Date(value);
    return Number.isNaN(date.getTime())
      ? "-"
      : date.toLocaleDateString("en-IN", {
          day: "2-digit",
          month: "short",
        });
  }

  const openScope = async (user) => {
    setError("");
    setMessage("");
    setScopeUser(user);
    setRejecting(false);
    setRejectReason("");
    setProofVerified(false);
    setVerificationNotes("");
    setScopeRows([]);
    setScopeLoading(true);

    try {
      const data = await apiRequest(`/users/${user.user_id}/scope`);

      setScopeRows(
        (data.data || []).map((row) => ({
          ...row,
          allAreas: Boolean(row.all_areas),
          selectedAreas: new Set(row.area_ids || [])
        }))
      );
    } catch (err) {
      setError(err.message || "Unable to load assigned scope.");
      setScopeUser(null);
    } finally {
      setScopeLoading(false);
    }
  };

  const reviewPendingUser = (userId) => {
    const applicant = pending.find((user) => user.user_id === userId);
    if (!applicant) {
      setError("The complete pending application could not be loaded.");
      return;
    }
    openScope({ ...applicant, pending: true });
  };

  const toggleScopeDisaster = (disasterId) => {
    setScopeRows((rows) =>
      rows.map((row) =>
        row.disaster_id === disasterId
          ? { ...row, assigned: !row.assigned, allAreas: false, selectedAreas: new Set() }
          : row
      )
    );
  };

  const toggleScopeArea = (disasterId, locationId) => {
    setScopeRows((rows) =>
      rows.map((row) => {
        if (row.disaster_id !== disasterId) return row;
        const next = new Set(row.selectedAreas);
        if (next.has(locationId)) next.delete(locationId);
        else next.add(locationId);
        return { ...row, allAreas: false, selectedAreas: next };
      })
    );
  };

  const toggleAllAreas = (disasterId) => {
    setScopeRows((rows) =>
      rows.map((row) =>
        row.disaster_id === disasterId
          ? { ...row, allAreas: !row.allAreas, selectedAreas: new Set() }
          : row
      )
    );
  };

  const saveScope = async () => {
    const assigned = scopeRows.filter((row) => row.assigned);
    if (assigned.length === 0) {
      setError("Assign at least one disaster.");
      return;
    }
    const missingArea = assigned.find((row) =>
      !row.allAreas && row.selectedAreas.size === 0
    );
    if (missingArea) {
      setError(`Choose at least one area or all areas for disaster #${missingArea.disaster_id}.`);
      return;
    }
    try {
      setScopeSaving(true);
      setError("");

      const disasters = scopeRows
        .filter((row) => row.assigned)
        .map((row) => ({
          disaster_id: row.disaster_id,
          all_areas: row.allAreas,
          area_ids: row.allAreas ? [] : Array.from(row.selectedAreas)
        }));

      const data = await apiRequest(`/users/${scopeUser.user_id}/scope`, {
        method: "PUT",
        body: JSON.stringify({ disasters })
      });

      setMessage(data.message || "Assigned scope saved.");
      setScopeUser(null);
      if (selectedDisasterId) {
        await loadDisasterAssignments(selectedDisasterId);
      }
    } catch (err) {
      setError(err.message || "Unable to save assigned scope.");
    } finally {
      setScopeSaving(false);
    }
  };

  const approveScope = async () => {
    if (!verificationNotes.trim()) {
      setError("Enter verification notes before approving this application.");
      return;
    }

    const assigned = scopeRows.filter((row) => row.assigned);
    if (assigned.length === 0) {
      setError("Assign at least one disaster before approval.");
      return;
    }
    const missingArea = assigned.find((row) =>
      !row.allAreas && row.selectedAreas.size === 0
    );
    if (missingArea) {
      setError(`Choose at least one area or all areas for disaster #${missingArea.disaster_id}.`);
      return;
    }
    try {
      setScopeSaving(true);
      setError("");

      const disasters = scopeRows
        .filter((row) => row.assigned)
        .map((row) => ({
          disaster_id: row.disaster_id,
          all_areas: row.allAreas,
          area_ids: row.allAreas ? [] : Array.from(row.selectedAreas)
        }));

      const data = await apiRequest(`/users/${scopeUser.user_id}/approve`, {
        method: "PUT",
        body: JSON.stringify({ disasters, proof_verified: proofVerified, verification_notes: verificationNotes.trim() })
      });

      setMessage(data.message || "Account approved.");
      setScopeUser(null);
      await Promise.all([fetchUsers(), fetchPending()]);
      if (selectedDisasterId) {
        await loadDisasterAssignments(selectedDisasterId);
      }
    } catch (err) {
      setError(err.message || "Unable to approve this registration.");
    } finally {
      setScopeSaving(false);
    }
  };

  const rejectRegistration = async () => {
    if (!rejectReason.trim()) {
      setError("Enter a reason before rejecting.");
      return;
    }
    try {
      setScopeSaving(true);
      setError("");

      const data = await apiRequest(`/users/${scopeUser.user_id}/reject`, {
        method: "PUT",
        body: JSON.stringify({ reason: rejectReason.trim() })
      });

      setMessage(data.message || "Registration rejected.");
      setScopeUser(null);
      await Promise.all([fetchUsers(), fetchPending()]);
    } catch (err) {
      setError(err.message || "Unable to reject this registration.");
    } finally {
      setScopeSaving(false);
    }
  };

  const loadDisasterAssignments = async (disasterId) => {
    const requestId = ++assignmentRequestId.current;
    setDisasterAssignments([]);
    setError("");

    if (!disasterId) {
      setAssignmentLoading(false);
      return;
    }

    try {
      setAssignmentLoading(true);
      const data = await apiRequest(
        `/users/assignments?disaster_id=${encodeURIComponent(disasterId)}`
      );
      if (requestId === assignmentRequestId.current) {
        setDisasterAssignments(data.data || []);
      }
    } catch (err) {
      if (requestId === assignmentRequestId.current) {
        setError(err.message || "Unable to load disaster assignments.");
      }
    } finally {
      if (requestId === assignmentRequestId.current) {
        setAssignmentLoading(false);
      }
    }
  };

  const handleDisasterChange = (event) => {
    const disasterId = event.target.value;
    setSelectedDisasterId(disasterId);
    loadDisasterAssignments(disasterId);
  };

  const filteredUsers = users.filter((user) => {
    const roleMatches =
      userRoleFilter === "all" || user.role === userRoleFilter;
    const status = user.account_status === "pending"
      ? "pending"
      : user.account_status === "rejected"
        ? "rejected"
        : user.is_active
          ? "active"
          : "inactive";
    const statusMatches =
      userStatusFilter === "all" || status === userStatusFilter;
    return roleMatches && statusMatches;
  });

  const filteredDisasterAssignments = disasterAssignments.filter(
    (assignment) =>
      assignmentRoleFilter === "all" ||
      assignment.role === assignmentRoleFilter
  );
  const selectedDisaster = disasters.find(
    (disaster) => String(disaster.disaster_id) === selectedDisasterId
  );

  const renderScopeEditor = () => (
    <section className="um-card um-scope-card">
      <div className="um-card-head">
        <h2>
          {scopeUser.pending
            ? `Application review — ${scopeUser.full_name}`
            : `Assigned scope — ${scopeUser.full_name}`}
        </h2>
        {scopeUser.pending && <span className="um-badge um-status-pending">Pending</span>}
      </div>

      {scopeUser.pending && (
        <div className="um-application-review">
          <h3>Applicant information</h3>
          <div className="um-table-wrap">
            <table className="um-table um-application-table">
              <tbody>
                <tr><th>Full name</th><td>{scopeUser.full_name}</td></tr>
                <tr><th>Email</th><td>{scopeUser.email}</td></tr>
                <tr><th>Mobile</th><td>{scopeUser.phone || "—"}</td></tr>
                <tr><th>Account type</th><td>{roleLabels[scopeUser.role] || scopeUser.role}</td></tr>
                <tr><th>Applying as</th><td>{authorityLabel(scopeUser.authority_type) || "—"}</td></tr>
                <tr><th>Designation</th><td>{scopeUser.designation_office || "—"}</td></tr>
                <tr><th>Organization</th><td>{scopeUser.organization_name || "—"}</td></tr>
                <tr><th>Location</th><td>{scopeUser.jurisdiction_text || "—"}</td></tr>
              </tbody>
            </table>
          </div>

          <h3>Reason for access</h3>
          <p className="um-review-text">{scopeUser.registration_reason || "No reason was provided."}</p>

          <h3>Area / Disaster requested</h3>
          <p className="um-review-text">{scopeUser.jurisdiction_text || "No area or disaster was specified."}</p>

          <h3>Proof of authority</h3>
          {scopeUser.has_proof ? (
            <div className="um-proof-row">
              <div>
                <strong>{scopeUser.proof_original_name || "Uploaded proof"}</strong>
                <small>Submitted document · View proof</small>
              </div>
              <button
                type="button"
                className="um-btn um-btn-small um-btn-secondary"
                onClick={() => viewProof(scopeUser)}
              >
                View uploaded proof
              </button>
            </div>
          ) : (
            <p className="um-review-text">No uploaded proof is available.</p>
          )}
        </div>
      )}

      <h3 className="um-subheading">
        {scopeUser.pending ? "Disaster assignment" : "Modify disaster scope"}
      </h3>
      <p className="um-card-note">
        Select at least one disaster and affected area, or explicitly select
        all affected areas. An empty area selection never grants access.
      </p>

      {scopeLoading ? (
        <p className="um-empty">Loading disaster assignments...</p>
      ) : scopeRows.length === 0 ? (
        <p className="um-empty">No disasters exist yet.</p>
      ) : (
        <div className="um-scope-list">
          {scopeRows.map((row) => {
            const disaster = disasters.find(
              (item) => item.disaster_id === row.disaster_id
            );
            const location = disaster
              ? [
                  disaster.location_name,
                  disaster.district,
                  disaster.state
                ].filter(Boolean).join(", ")
              : "";

            return (
              <div className="um-scope-row" key={row.disaster_id}>
                <label className="um-scope-disaster">
                  <input
                    type="checkbox"
                    checked={row.assigned}
                    onChange={() => toggleScopeDisaster(row.disaster_id)}
                  />
                  <span>
                    <strong>
                      {disaster?.disaster_type || row.disaster_type} #{row.disaster_id}
                      {location ? ` — ${location}` : ""}
                    </strong>
                    <small>Current status: {disaster?.status || row.status}</small>
                  </span>
                </label>

                {row.assigned && row.areas.length > 0 && (
                  <div className="um-scope-areas">
                    <label>
                      <input
                        type="checkbox"
                        checked={row.allAreas}
                        onChange={() => toggleAllAreas(row.disaster_id)}
                      />
                      All affected areas in this disaster
                    </label>
                    {!row.allAreas && row.areas.map((area) => (
                      <label key={area.location_id}>
                        <input
                          type="checkbox"
                          checked={row.selectedAreas.has(area.location_id)}
                          onChange={() => toggleScopeArea(row.disaster_id, area.location_id)}
                        />
                        {area.location_name}
                      </label>
                    ))}
                  </div>
                )}

                {row.assigned && row.areas.length === 0 && (
                  <p className="um-no-areas">This disaster has no affected areas to assign.</p>
                )}
              </div>
            );
          })}
        </div>
      )}

      {scopeUser.pending && !rejecting && (
        <div className="um-review-verification">
          <h3>Admin verification notes</h3>
          <p className="um-card-note">
            Record how the applicant's identity and authority were checked.
          </p>
          <label htmlFor="verify_notes">Verification notes</label>
          <textarea
            id="verify_notes"
            value={verificationNotes}
            maxLength={500}
            rows={3}
            onChange={(event) => setVerificationNotes(event.target.value)}
            placeholder="e.g. Verified the submitted documents and contacted the issuing organization."
          />
          <label className="um-checkbox-label">
            <input
              type="checkbox"
              checked={proofVerified}
              onChange={(event) => setProofVerified(event.target.checked)}
            />
            I have verified this applicant's proof and authority
          </label>
        </div>
      )}

      {scopeUser.pending && rejecting && (
        <div className="um-field um-reject-field">
          <label htmlFor="reject_reason">Reason for rejecting</label>
          <input
            id="reject_reason"
            value={rejectReason}
            maxLength={500}
            onChange={(event) => setRejectReason(event.target.value)}
            placeholder="Shown to the administrator record only"
          />
        </div>
      )}

      <h3 className="um-subheading">Final decision</h3>
      <div className="um-form-actions">
        {scopeUser.pending ? (
          <>
            {!rejecting && (
              <button
                type="button"
                className="um-btn um-btn-primary"
                onClick={approveScope}
                disabled={
                  scopeSaving ||
                  scopeLoading ||
                  !proofVerified ||
                  !verificationNotes.trim() ||
                  !scopeUser.has_proof ||
                  !scopeRows.some((row) => row.assigned) ||
                  scopeRows.some((row) =>
                    row.assigned && !row.allAreas && row.selectedAreas.size === 0
                  )
                }
                title={proofVerified ? undefined : "Verify the applicant's proof first"}
              >
                {scopeSaving ? "Approving..." : "Approve with this scope"}
              </button>
            )}
            {rejecting ? (
              <button
                type="button"
                className="um-btn um-btn-danger"
                onClick={rejectRegistration}
                disabled={scopeSaving}
              >
                {scopeSaving ? "Rejecting..." : "Confirm rejection"}
              </button>
            ) : (
              <button
                type="button"
                className="um-btn um-btn-danger"
                onClick={() => setRejecting(true)}
                disabled={scopeSaving}
              >
                Reject
              </button>
            )}
          </>
        ) : (
          <button
            type="button"
            className="um-btn um-btn-primary"
            onClick={saveScope}
            disabled={scopeSaving || scopeLoading}
          >
            {scopeSaving ? "Saving..." : "Save scope"}
          </button>
        )}
        <button
          type="button"
          className="um-btn um-btn-secondary"
          onClick={() => setScopeUser(null)}
          disabled={scopeSaving}
        >
          Cancel
        </button>
      </div>
    </section>
  );

  return (
    <div className="module-page um-page">
      <header className="um-header">
        <div>
          <h1>User Management</h1>
          <p>Manage ReliefSync accounts, registration approvals, disaster assignments and user access.</p>
        </div>

        <button
          type="button"
          className={showForm ? "um-btn um-btn-secondary" : "um-btn um-btn-primary"}
          onClick={() => setShowForm(!showForm)}
        >
          {showForm ? "Cancel" : "+ Add New User"}
        </button>
      </header>

      {error && (
        <div className="um-alert um-alert-error" role="alert">
          {error}
        </div>
      )}
      {message && (
        <div className="um-alert um-alert-success" role="status">
          {message}
        </div>
      )}

      <section className="um-stats" aria-label="User overview">
        <article className="um-stat">
          <span className="um-stat-label">Total Users</span>
          <strong className="um-stat-value">{users.length}</strong>
        </article>

        <article className="um-stat">
          <span className="um-stat-label">Active Users</span>
          <strong className="um-stat-value">{activeUsers}</strong>
        </article>

        <article className="um-stat">
          <span className="um-stat-label">Coordinators</span>
          <strong className="um-stat-value">{coordinators}</strong>
        </article>

        <article className="um-stat">
          <span className="um-stat-label">NGOs</span>
          <strong className="um-stat-value">{ngos}</strong>
        </article>
      </section>

      <section className="um-card" aria-label="Pending approvals">
        <div className="um-card-head">
          <h2>Pending Approvals</h2>
          {pending.length > 0 && (
            <span className="um-count">{pending.length} waiting for review</span>
          )}
        </div>

        {pending.length === 0 ? (
          <p className="um-empty">No registrations are waiting for approval.</p>
        ) : (
          <div className="um-table-wrap">
            <table className="um-table">
              <thead>
                <tr>
                  <th>Applicant</th>
                  <th>Type</th>
                  <th>Organization</th>
                  <th>Requested</th>
                  <th className="um-col-action">Action</th>
                </tr>
              </thead>
              <tbody>
                {pending.map((user) => (
                  <tr key={user.user_id}>
                    <td className="um-name">{user.full_name}</td>
                    <td>
                      <span className={`um-badge um-role-${user.role}`}>
                        {roleLabels[user.role] || user.role}
                      </span>
                    </td>
                    <td>{user.organization_name || "—"}</td>
                    <td>{formatDate(user.created_at)}</td>
                    <td className="um-col-action">
                      <button
                        type="button"
                        className="um-btn um-btn-small um-btn-primary"
                        onClick={() => reviewPendingUser(user.user_id)}
                      >
                        Review Request
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {scopeUser?.pending && renderScopeEditor()}

      <section className="um-card" aria-label="Public admin contact">
        <div className="um-card-head">
          <div>
            <h2>Public Admin Contact</h2>
            <p className="um-card-note">Contact information displayed on the public homepage, login and registration pages.</p>
          </div>
          <button
            type="button"
            className="um-btn um-btn-secondary"
            onClick={() => setShowContactForm((visible) => !visible)}
          >
            {showContactForm ? "Cancel" : "Edit Public Admin Contact"}
          </button>
        </div>
        {showContactForm && <form className="um-form" onSubmit={saveContact}>
            {[
              ["contact_name", "Admin name"],
              ["contact_designation", "Admin designation"],
              ["contact_phone", "Phone number"],
              ["contact_email", "Email"],
              ["contact_hours", "Working hours"]
            ].map(([key, label]) => (
              <div className="um-field" key={key}>
                <label htmlFor={key}>{label}</label>
                <input id={key} value={contact[key] || ""} maxLength={200} onChange={(e) => setContact({ ...contact, [key]: e.target.value })} />
              </div>
            ))}
          <div className="um-form-actions">
            <button type="submit" className="um-btn um-btn-primary" disabled={contactSaving}>{contactSaving ? "Saving..." : "Save contact details"}</button>
            <button type="button" className="um-btn um-btn-secondary" onClick={() => setShowContactForm(false)} disabled={contactSaving}>Cancel</button>
          </div>
        </form>}
      </section>

      <section className="um-card">
        <div className="um-card-head">
          <h2>Registered Users</h2>
          {!loading && users.length > 0 && (
            <span className="um-count">{filteredUsers.length} of {users.length} accounts</span>
          )}
        </div>

        <div className="um-filters" aria-label="Registered user filters">
          <label>
            User category
            <select value={userRoleFilter} onChange={(event) => setUserRoleFilter(event.target.value)}>
              <option value="all">All users</option>
              <option value="admin">Admin</option>
              <option value="coordinator">Coordinators</option>
              <option value="ngo">NGOs</option>
              <option value="volunteer">Volunteers</option>
            </select>
          </label>
          <label>
            Account status
            <select value={userStatusFilter} onChange={(event) => setUserStatusFilter(event.target.value)}>
              <option value="all">All statuses</option>
              <option value="active">Active</option>
              <option value="inactive">Inactive</option>
              <option value="pending">Pending approval</option>
              <option value="rejected">Rejected</option>
            </select>
          </label>
        </div>

        {loading ? (
          <p className="um-empty">Loading users...</p>
        ) : filteredUsers.length === 0 ? (
          <p className="um-empty">No users match these filters.</p>
        ) : (
          <div className="um-table-wrap">
            <table className="um-table">
              <thead>
                <tr>
                  <th>ID</th>
                  <th>Name</th>
                  <th>Role</th>
                  <th>Organization</th>
                  <th>Status</th>
                  <th className="um-col-action">Action</th>
                </tr>
              </thead>

              <tbody>
                {filteredUsers.map((user) => (
                  <tr key={user.user_id}>
                    <td>{user.user_id}</td>
                    <td className="um-name">{user.full_name}</td>
                    <td>
                      <span className={`um-badge um-role-${user.role}`}>
                        {roleLabels[user.role] || user.role}
                      </span>
                    </td>
                    <td>{user.organization_name || "—"}</td>
                    <td>
                      <span
                        className={`um-badge ${
                          user.is_active
                            ? "um-status-active"
                            : "um-status-inactive"
                        }`}
                      >
                        {user.account_status === "pending"
                          ? "Pending approval"
                          : user.account_status === "rejected"
                          ? "Rejected"
                          : user.is_active
                          ? "Active"
                          : "Inactive"}
                      </span>
                    </td>
                    <td className="um-col-action">
                      {user.role === "admin" ? (
                        <span className="um-protected">Protected</span>
                      ) : user.account_status === "pending" ? (
                        <button
                          type="button"
                          className="um-btn um-btn-small um-btn-primary"
                          onClick={() => openScope({ ...user, pending: true })}
                        >
                          Review
                        </button>
                      ) : user.account_status === "rejected" ? (
                        <span className="um-protected">Rejected</span>
                      ) : (
                        <>
                          {(user.role === "coordinator" ||
                            user.role === "ngo") && (
                            <button
                              type="button"
                              className="um-btn um-btn-small um-btn-secondary"
                              onClick={() => openScope(user)}
                              style={{ marginRight: "8px" }}
                            >
                              Assigned scope
                            </button>
                          )}

                          <button
                            type="button"
                            className={`um-btn um-btn-small ${
                              user.is_active
                                ? "um-btn-danger"
                                : "um-btn-success"
                            }`}
                            onClick={() => toggleStatus(user)}
                          >
                            {user.is_active
                              ? "Deactivate"
                              : "Activate"}
                          </button>
                        </>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {showForm && (
          <div className="um-create-form">
            <h3>Create Account</h3>
            <p className="um-card-note">
              New accounts can be Coordinator or NGO. Volunteers register
              themselves from the public registration page.
            </p>
            <form className="um-form" onSubmit={handleCreateUser}>
              <div className="um-field">
                <label htmlFor="full_name">Full Name</label>
                <input id="full_name" name="full_name" value={form.full_name} onChange={handleChange} required />
              </div>
              <div className="um-field">
                <label htmlFor="email">Email Address</label>
                <input id="email" name="email" type="email" value={form.email} onChange={handleChange} required />
              </div>
              <div className="um-field">
                <label htmlFor="password">Temporary Password</label>
                <input id="password" name="password" type="password" minLength={8} value={form.password} onChange={handleChange} required />
                <small>The user can change it later from My profile.</small>
              </div>
              <div className="um-field">
                <label htmlFor="role">Account Role</label>
                <select id="role" name="role" value={form.role} onChange={handleChange}>
                  <option value="coordinator">Coordinator</option>
                  <option value="ngo">NGO</option>
                </select>
              </div>
              <div className="um-form-actions">
                <button type="submit" className="um-btn um-btn-primary" disabled={submitting}>
                  {submitting ? "Creating..." : "Create Account"}
                </button>
                <button type="button" className="um-btn um-btn-secondary" onClick={() => setShowForm(false)}>
                  Cancel
                </button>
              </div>
            </form>
          </div>
        )}
      </section>

      <section className="um-card" aria-label="Disaster-wise user assignments">
        <div className="um-card-head">
          <div>
            <h2>Disaster-wise User Assignments</h2>
            <p className="um-card-note">Select a disaster to view the users assigned to it.</p>
          </div>
        </div>

        <div className="um-assignment-controls">
          <label>
            Select a disaster
            <select value={selectedDisasterId} onChange={handleDisasterChange}>
              <option value="">Select a disaster</option>
              {disasters.map((disaster) => (
                <option key={disaster.disaster_id} value={disaster.disaster_id}>
                  {disaster.disaster_type} — {disaster.location_name || "Unknown location"} (#{disaster.disaster_id})
                </option>
              ))}
            </select>
          </label>
          <label>
            Role
            <select
              value={assignmentRoleFilter}
              onChange={(event) => setAssignmentRoleFilter(event.target.value)}
              disabled={!selectedDisasterId}
            >
              <option value="all">All</option>
              <option value="ngo">NGOs</option>
              <option value="coordinator">Coordinators</option>
              <option value="volunteer">Volunteers</option>
            </select>
          </label>
        </div>

        {selectedDisaster && (
            <div className="um-selected-disaster">
              <div>
                <span>Selected disaster</span>
                <strong>
                  {selectedDisaster.disaster_type} — {[
                    selectedDisaster.location_name,
                    selectedDisaster.district,
                    selectedDisaster.state
                  ].filter(Boolean).join(", ")} (#{selectedDisaster.disaster_id})
                </strong>
              </div>
              <span className="um-badge">{selectedDisaster.status}</span>
            </div>
        )}

        {!selectedDisasterId ? (
          <p className="um-empty">Select a disaster to view its assigned users.</p>
        ) : assignmentLoading ? (
          <p className="um-empty">Loading assigned users...</p>
        ) : filteredDisasterAssignments.length === 0 ? (
          <p className="um-empty">No users match this disaster and role filter.</p>
        ) : (
          <div className="um-table-wrap">
            <table className="um-table">
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Role</th>
                  <th>Assigned area</th>
                  <th>Status</th>
                  <th className="um-col-action">Action</th>
                </tr>
              </thead>
              <tbody>
                {filteredDisasterAssignments.map((assignment) => {
                  const status = assignment.account_status !== "active"
                    ? assignment.account_status
                    : assignment.is_active
                      ? "active"
                      : "inactive";
                  return (
                    <tr key={`${assignment.user_id}-${assignment.role}`}>
                      <td className="um-name">{assignment.full_name}</td>
                      <td>
                        <span className={`um-badge um-role-${assignment.role}`}>
                          {roleLabels[assignment.role] || assignment.role}
                        </span>
                      </td>
                      <td>{assignment.assigned_area || "—"}</td>
                      <td>
                        <span className={`um-badge um-status-${status}`}>
                          {status === "active" ? "Active" : status === "inactive" ? "Inactive" : status}
                        </span>
                        {assignment.assignment_status && (
                          <small className="um-assignment-status">
                            Task: {assignment.assignment_status.replaceAll("_", " ")}
                          </small>
                        )}
                      </td>
                      <td className="um-col-action">
                        {["coordinator", "ngo"].includes(assignment.role) ? (
                          <button
                            type="button"
                            className="um-btn um-btn-small um-btn-secondary"
                            onClick={() => {
                              const user = users.find((item) => item.user_id === assignment.user_id);
                              if (user) openScope(user);
                            }}
                          >
                            Edit scope
                          </button>
                        ) : (
                          <span className="um-protected">Volunteer assignment</span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {scopeUser && !scopeUser.pending && renderScopeEditor()}
    </div>
  );
}

export default UserManagement;
