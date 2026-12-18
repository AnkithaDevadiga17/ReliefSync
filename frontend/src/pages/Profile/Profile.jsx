import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { useAuth } from "../../context/AuthContext";
import { apiRequest } from "../../services/api";
import { PageHeader, SectionCard } from "../../components/ModuleUI";
import "../../styles/Modules.css";
import "./Profile.css";

const ROLE_LABELS = {
  admin: "Administrator",
  coordinator: "Coordinator",
  ngo: "NGO partner",
  volunteer: "Volunteer"
};

const ROLE_NOTES = {
  admin: "You can manage every disaster, area, user and record in the system.",
  coordinator: "You manage the disasters and affected areas assigned to you.",
  ngo: "You work within the disasters and areas assigned to you and can record donations and impact reports.",
  volunteer: "You can see your assigned tasks and the areas you serve, and mark tasks as completed."
};

function initials(name) {
  const parts = String(name || "?").trim().split(/\s+/).filter(Boolean);
  return ((parts[0]?.[0] || "?") + (parts.length > 1 ? parts[parts.length - 1][0] : "")).toUpperCase();
}

// Guidance only: the server enforces the real rule (at least 8 characters).
function passwordStrength(value) {
  const checks = [
    { label: "At least 8 characters", ok: value.length >= 8 },
    { label: "A lowercase and an uppercase letter", ok: /[a-z]/.test(value) && /[A-Z]/.test(value) },
    { label: "A number", ok: /\d/.test(value) },
    { label: "A symbol", ok: /[^A-Za-z0-9]/.test(value) }
  ];
  const passed = checks.filter((c) => c.ok).length;
  const level = !value ? 0 : value.length < 8 ? 1 : Math.min(4, Math.max(2, passed));
  return { checks, level, label: ["", "Too short", "Fair", "Good", "Strong"][level] };
}

function PasswordField({ label, value, onChange, autoComplete, minLength, describedBy }) {
  const [shown, setShown] = useState(false);
  return (
    <label className="profile-field">
      <span>{label}</span>
      <span className="profile-input-wrap">
        <input
          type={shown ? "text" : "password"}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          required
          minLength={minLength}
          autoComplete={autoComplete}
          aria-describedby={describedBy}
        />
        <button
          type="button"
          className="profile-show"
          onClick={() => setShown(!shown)}
          aria-label={`${shown ? "Hide" : "Show"} ${label.toLowerCase()}`}
        >
          {shown ? "Hide" : "Show"}
        </button>
      </span>
    </label>
  );
}

export default function Profile() {
  const { user, logout } = useAuth();
  const navigate = useNavigate();

  const [open, setOpen] = useState(false);
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const [volunteer, setVolunteer] = useState(null);

  const role = String(user?.role || "").toLowerCase();
  const strength = passwordStrength(newPassword);
  const mismatch = confirmPassword !== "" && confirmPassword !== newPassword;

  // Volunteers also see their home area and availability.
  useEffect(() => {
    if (role !== "volunteer") return undefined;
    let active = true;
    apiRequest("/volunteer/my-dashboard")
      .then((result) => { if (active) setVolunteer(result.profile || null); })
      .catch(() => { if (active) setVolunteer(null); });
    return () => { active = false; };
  }, [role]);

  async function signOut() {
    try { await logout(); } finally { navigate("/login", { replace: true }); }
  }

  function resetForm() {
    setCurrentPassword("");
    setNewPassword("");
    setConfirmPassword("");
    setError("");
  }

  function toggle() {
    if (open) resetForm();
    setMessage("");
    setOpen(!open);
  }

  async function changePassword(e) {
    e.preventDefault();
    setError("");
    setMessage("");
    if (newPassword.length < 8) { setError("New password must contain at least 8 characters."); return; }
    if (newPassword === currentPassword) { setError("Choose a new password that is different from the current one."); return; }
    if (newPassword !== confirmPassword) { setError("New passwords do not match."); return; }
    setBusy(true);
    try {
      const result = await apiRequest("/change-password", {
        method: "POST",
        body: JSON.stringify({ current_password: currentPassword, new_password: newPassword })
      });
      resetForm();
      setOpen(false);
      setMessage(result.message || "Password changed successfully.");
    } catch (err) {
      setError(err.message || "Could not change password.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="module-page">
      <PageHeader title="My Profile" description="Your ReliefSync account and security settings." />

      <SectionCard title="Account">
        <div className="profile-summary">
          <div className="profile-avatar" aria-hidden="true">{initials(user?.full_name)}</div>
          <div className="profile-summary-text">
            <h3>{user?.full_name || "—"}</h3>
            <p>{user?.email || "—"}</p>
            <span className={`profile-role profile-role-${role || "unknown"}`}>
              {ROLE_LABELS[role] || user?.role || "—"}
            </span>
          </div>
        </div>

        <dl className="profile-details">
          <dt>Full name</dt><dd>{user?.full_name || "—"}</dd>
          <dt>Email</dt><dd>{user?.email || "—"}</dd>
          <dt>Role</dt><dd>{ROLE_LABELS[role] || user?.role || "—"}</dd>
          <dt>User ID</dt><dd>{user?.user_id ?? "—"}</dd>
          {role === "volunteer" && volunteer && (
            <>
              <dt>Home area</dt><dd>{volunteer.area_name || "—"}</dd>
              <dt>Home base</dt><dd>{volunteer.location_name || "—"}</dd>
              <dt>Availability</dt>
              <dd className="profile-capitalise">{volunteer.availability || "—"}</dd>
            </>
          )}
        </dl>
        <p className="module-muted">{ROLE_NOTES[role] || "Your role decides which modules you can open."}</p>
      </SectionCard>

      <SectionCard title="Security">
        {message && <p role="status" className="profile-success">{message}</p>}

        <div className="profile-security-row">
          <div>
            <strong>Password</strong>
            <p className="module-muted">Use a password you don't use anywhere else.</p>
          </div>
          <button
            type="button"
            className="profile-toggle"
            aria-expanded={open}
            aria-controls="change-password-panel"
            onClick={toggle}
          >
            Change password <span aria-hidden="true" className={open ? "profile-chevron open" : "profile-chevron"}>▾</span>
          </button>
        </div>

        {open && (
          <form id="change-password-panel" className="profile-panel" onSubmit={changePassword} noValidate>
            <PasswordField
              label="Current password"
              value={currentPassword}
              onChange={setCurrentPassword}
              autoComplete="current-password"
            />
            <PasswordField
              label="New password"
              value={newPassword}
              onChange={setNewPassword}
              autoComplete="new-password"
              minLength={8}
              describedBy="password-hints"
            />

            {newPassword && (
              <div id="password-hints" className="profile-strength">
                <div className="profile-meter" aria-hidden="true">
                  {[1, 2, 3, 4].map((n) => (
                    <span key={n} className={n <= strength.level ? `on level-${strength.level}` : ""} />
                  ))}
                </div>
                <p>Strength: <strong>{strength.label}</strong></p>
                <ul>
                  {strength.checks.map((c) => (
                    <li key={c.label} className={c.ok ? "ok" : ""}>{c.ok ? "✓" : "○"} {c.label}</li>
                  ))}
                </ul>
              </div>
            )}

            <PasswordField
              label="Confirm new password"
              value={confirmPassword}
              onChange={setConfirmPassword}
              autoComplete="new-password"
            />
            {mismatch && <p className="profile-error" role="alert">Passwords do not match yet.</p>}
            {error && <p className="profile-error" role="alert">{error}</p>}

            <div className="profile-actions">
              <button type="submit" className="module-primary-button" disabled={busy}>
                {busy ? "Updating..." : "Update password"}
              </button>
              <button type="button" className="profile-cancel" onClick={toggle} disabled={busy}>Cancel</button>
            </div>
          </form>
        )}
      </SectionCard>

      <div className="profile-footer">
        <Link to="/dashboard" className="module-button">Back to dashboard</Link>
        <button type="button" className="module-button" onClick={signOut}>Logout</button>
      </div>
    </div>
  );
}
