import { useEffect, useState } from "react";

import { StatusBadge } from "../../components/ModuleUI";
import { apiFetch, API_BASE_URL } from "../../services/api";

const LEVEL_LABELS = { low: "Low", medium: "Medium", high: "High", critical: "Critical" };

function RiskAreaPredictions({ disasterId }) {
  const [predictions, setPredictions] = useState([]);
  const [excluded, setExcluded] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let active = true;
    const query = new URLSearchParams();
    if (disasterId) query.set("disaster_id", disasterId);

    apiFetch(`${API_BASE_URL}/analytics/risk-area-predictions?${query}`)
      .then(async (response) => {
        const body = await response.json();
        if (!response.ok || !body.success) {
          throw new Error(body.message || "Risk information could not be loaded.");
        }
        return body;
      })
      .then((body) => {
        if (!active) return;
        setPredictions(body.data || []);
        setExcluded(body.excluded || null);
      })
      .catch((err) => {
        if (active) setError(err.message || "Risk information could not be loaded.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => { active = false; };
  }, [disasterId]);

  const excludedCount = excluded
    ? excluded.coordinates + excluded.disaster_type
    : 0;

  return (
    <div className="insights-forecast-card">
      <h4>Risk estimates for affected areas</h4>
      <p className="insights-muted">
        These estimates come from the installed trained risk model. They show
        possible severity, not confirmed outcomes or the number of people affected.
      </p>
      {loading && <p className="insights-muted">Loading risk estimates…</p>}
      {error && <p className="insights-error">{error}</p>}
      {!loading && !error && predictions.length === 0 && (
        <p className="insights-muted">
          No area risk estimates are available. An active disaster, supported
          disaster type and area coordinates are needed.
        </p>
      )}
      {!loading && !error && predictions.length > 0 && (
        <table className="module-table">
          <thead>
            <tr>
              <th>Affected area</th>
              <th>District</th>
              <th>Disaster</th>
              <th>Risk level</th>
              <th>Chance of severe impact</th>
            </tr>
          </thead>
          <tbody>
            {predictions.map((item) => (
              <tr key={`${item.disaster_id}-${item.area_id}`}>
                <td>{item.area_name}</td>
                <td>{item.district || "—"}</td>
                <td>#{item.disaster_id} {item.disaster_type}</td>
                <td><StatusBadge status={LEVEL_LABELS[item.risk_level] || item.risk_level} /></td>
                <td>{(item.risk_score * 100).toFixed(1)}%</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {excludedCount > 0 && (
        <p className="insights-muted">
          {excludedCount} area{excludedCount === 1 ? " was" : "s were"} left out
          because its coordinates or disaster type could not be used.
        </p>
      )}
    </div>
  );
}

export default function RiskModelPanel({ data, disasterId }) {
  const risk = data.models.risk;
  return risk.trained
    ? <RiskAreaPredictions key={disasterId || "all"} disasterId={disasterId} />
    : <p className="insights-banner" role="note">
        Risk estimates are unavailable because no trained risk model is installed.
      </p>;
}
