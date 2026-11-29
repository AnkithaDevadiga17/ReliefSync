
import { useEffect, useState } from "react";
import { apiRequest } from "../../services/api";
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

  useEffect(() => {
    fetchUsers();
  }, []);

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
            is_active: !Boolean(user.is_active),
          }),
        }
      );

      setMessage(data.message);
      await fetchUsers();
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
          year: "numeric",
        });
  }

  const openScope = async (user) => {
    setError("");
    setMessage("");
    setScopeUser(user);
    setScopeRows([]);
    setScopeLoading(true);

    try {
      const data = await apiRequest(`/users/${user.user_id}/scope`);

      setScopeRows(
        (data.data || []).map((row) => ({
          ...row,
          // empty list = every area of that disaster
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

  const toggleScopeDisaster = (disasterId) => {
    setScopeRows((rows) =>
      rows.map((row) =>
        row.disaster_id === disasterId
          ? { ...row, assigned: !row.assigned, selectedAreas: new Set() }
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
        return { ...row, selectedAreas: next };
      })
    );
  };

  const saveScope = async () => {
    try {
      setScopeSaving(true);
      setError("");

      const disasters = scopeRows
        .filter((row) => row.assigned)
        .map((row) => ({
          disaster_id: row.disaster_id,
          // Every area ticked = no narrowing, so new areas stay in scope.
          area_ids:
            row.selectedAreas.size === row.areas.length
              ? []
              : Array.from(row.selectedAreas)
        }));

      const data = await apiRequest(`/users/${scopeUser.user_id}/scope`, {
        method: "PUT",
        body: JSON.stringify({ disasters })
      });

      setMessage(data.message || "Assigned scope saved.");
      setScopeUser(null);
    } catch (err) {
      setError(err.message || "Unable to save assigned scope.");
    } finally {
      setScopeSaving(false);
    }
  };

  return (
    <div className="module-page um-page">
      <header className="um-header">
        <div>
          <h1>User Management</h1>
          <p>Manage ReliefSync accounts, roles and user access.</p>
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

      {showForm && (
        <section className="um-card">
          <h2>Create Account</h2>
          <p className="um-card-note">
            New accounts can be Coordinator or NGO. Volunteers register
            themselves from the public registration page.
          </p>

          <form className="um-form" onSubmit={handleCreateUser}>
            <div className="um-field">
              <label htmlFor="full_name">Full Name</label>
              <input
                id="full_name"
                name="full_name"
                placeholder="e.g. Akshay Kumar"
                value={form.full_name}
                onChange={handleChange}
                required
              />
            </div>

            <div className="um-field">
              <label htmlFor="email">Email Address</label>
              <input
                id="email"
                name="email"
                type="email"
                placeholder="name@example.com"
                value={form.email}
                onChange={handleChange}
                required
              />
            </div>

            <div className="um-field">
              <label htmlFor="password">Temporary Password</label>
              <input
                id="password"
                name="password"
                type="password"
                minLength={8}
                placeholder="At least 8 characters"
                value={form.password}
                onChange={handleChange}
                required
              />
              <small>The user can change it later from My profile.</small>
            </div>

            <div className="um-field">
              <label htmlFor="role">Account Role</label>
              <select
                id="role"
                name="role"
                value={form.role}
                onChange={handleChange}
              >
                <option value="coordinator">Coordinator</option>
                <option value="ngo">NGO</option>
              </select>
            </div>

            <div className="um-form-actions">
              <button
                type="submit"
                className="um-btn um-btn-primary"
                disabled={submitting}
              >
                {submitting ? "Creating..." : "Create Account"}
              </button>
              <button
                type="button"
                className="um-btn um-btn-secondary"
                onClick={() => setShowForm(false)}
              >
                Cancel
              </button>
            </div>
          </form>
        </section>
      )}

      <section className="um-card">
        <div className="um-card-head">
          <h2>Registered Users</h2>
          {!loading && users.length > 0 && (
            <span className="um-count">{users.length} accounts</span>
          )}
        </div>

        {loading ? (
          <p className="um-empty">Loading users...</p>
        ) : users.length === 0 ? (
          <p className="um-empty">No registered users found.</p>
        ) : (
          <div className="um-table-wrap">
            <table className="um-table">
              <thead>
                <tr>
                  <th>ID</th>
                  <th>Name</th>
                  <th>Email</th>
                  <th>Role</th>
                  <th>Status</th>
                  <th>Created</th>
                  <th className="um-col-action">Action</th>
                </tr>
              </thead>

              <tbody>
                {users.map((user) => (
                  <tr key={user.user_id}>
                    <td>{user.user_id}</td>
                    <td className="um-name">{user.full_name}</td>
                    <td className="um-email">{user.email}</td>
                    <td>
                      <span className={`um-badge um-role-${user.role}`}>
                        {roleLabels[user.role] || user.role}
                      </span>
                    </td>
                    <td>
                      <span
                        className={`um-badge ${
                          Boolean(user.is_active)
                            ? "um-status-active"
                            : "um-status-inactive"
                        }`}
                      >
                        {Boolean(user.is_active) ? "Active" : "Inactive"}
                      </span>
                    </td>
                    <td>{formatDate(user.created_at)}</td>
                    <td className="um-col-action">
                      {user.role === "admin" ? (
                        <span className="um-protected">Protected</span>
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
                              Boolean(user.is_active)
                                ? "um-btn-danger"
                                : "um-btn-success"
                            }`}
                            onClick={() => toggleStatus(user)}
                          >
                            {Boolean(user.is_active)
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
      </section>

      {scopeUser && (
        <section className="um-card um-scope-card">
          <div className="um-card-head">
            <h2>Assigned scope — {scopeUser.full_name}</h2>
          </div>

          <p className="um-card-note">
            This {scopeUser.role} can only see and work on the disasters ticked
            below. Tick specific areas to narrow further; with no area ticked
            (or all ticked) every area of that disaster is allowed. A user with
            nothing ticked sees no disaster data.
          </p>

          {scopeLoading ? (
            <p className="um-empty">Loading...</p>
          ) : scopeRows.length === 0 ? (
            <p className="um-empty">No disasters exist yet.</p>
          ) : (
            <div className="um-scope-list">
              {scopeRows.map((row) => (
                <div className="um-scope-row" key={row.disaster_id}>
                  <label className="um-scope-disaster">
                    <input
                      type="checkbox"
                      checked={row.assigned}
                      onChange={() => toggleScopeDisaster(row.disaster_id)}
                    />
                    {" "}
                    <strong>{row.disaster_type}</strong> (#{row.disaster_id}) — {row.status}
                  </label>

                  {row.assigned && row.areas.length > 0 && (
                    <div className="um-scope-areas">
                      {row.areas.map((area) => (
                        <label key={area.location_id}>
                          <input
                            type="checkbox"
                            checked={row.selectedAreas.has(area.location_id)}
                            onChange={() =>
                              toggleScopeArea(row.disaster_id, area.location_id)
                            }
                          />
                          {" "}{area.location_name}
                        </label>
                      ))}
                    </div>
                  )}
                </div>
              ))}
            </div>
          )}

          <div className="um-form-actions">
            <button
              type="button"
              className="um-btn um-btn-primary"
              onClick={saveScope}
              disabled={scopeSaving || scopeLoading}
            >
              {scopeSaving ? "Saving..." : "Save scope"}
            </button>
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
      )}
    </div>
  );
}

export default UserManagement;
