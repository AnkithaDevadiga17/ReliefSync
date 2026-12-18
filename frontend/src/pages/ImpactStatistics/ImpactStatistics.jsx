import { useEffect, useMemo, useState } from "react";

import {
  DataTable,
  PageHeader,
  SectionCard,
  StatGrid,
  StatCard
} from "../../components/ModuleUI";

import { apiRequest } from "../../services/api";
import { useAuth } from "../../context/AuthContext";

import "../../styles/Modules.css";
import "./ImpactStatistics.css";


const FIELDS = [
  ["deaths_count", "Deaths"],
  ["injured_count", "Injured"],
  ["missing_count", "Missing"],
  ["rescued_count", "Rescued"],
  ["affected_population", "Affected population"]
];

const STATUS_LABEL = {
  unverified: "Unverified",
  partially_verified: "Partially verified",
  verified: "Verified"
};

const emptyForm = {
  location_id: "",
  deaths_count: "0",
  injured_count: "0",
  missing_count: "0",
  rescued_count: "0",
  affected_population: "0",
  statistics_date: "",
  source_name: "",
  source_reference: "",
  notes: "",
  correction_of: ""
};

const nf = new Intl.NumberFormat("en-IN");
const num = (v) => nf.format(Number(v || 0));

function fmtDate(value) {
  if (!value) return "—";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return date.toLocaleString("en-IN", {
    day: "2-digit", month: "short", year: "numeric",
    hour: "2-digit", minute: "2-digit"
  });
}

const todayLocal = () => {
  const d = new Date();
  d.setMinutes(d.getMinutes() - d.getTimezoneOffset());
  return d.toISOString().slice(0, 16);
};

function Badge({ status }) {
  return (
    <span className={`impact-badge ${status}`}>
      {STATUS_LABEL[status] || status}
    </span>
  );
}


/* ---------- area comparison bars ---------- */
function AreaBars({ rows, metric }) {

  const data = rows.filter(r => r.report);

  if (data.length < 2) {
    return <div className="impact-chart-empty">Area comparison needs reports for at least two areas.</div>;
  }

  const max = Math.max(...data.map(r => Number(r.report[metric] || 0)), 1);

  return (
    <div className="impact-bars">
      {data.map(r => (
        <div className="impact-bar-row" key={r.location_id}>
          <span title={r.area_name}>{r.area_name}</span>
          <div className="impact-bar-track">
            <div
              className="impact-bar-fill"
              style={{ width: `${(Number(r.report[metric] || 0) / max) * 100}%` }}
            />
          </div>
          <strong>{num(r.report[metric])}</strong>
        </div>
      ))}
    </div>
  );
}


/* ---------- trend over time (latest report per area at each date) ---------- */
function TrendLine({ history, metric }) {

  const points = useMemo(() => {

    const dates = [...new Set(history.map(r => r.statistics_date))].sort();

    return dates.map(date => {

      const latest = {};

      history
        .filter(r => String(r.statistics_date) <= String(date))
        .sort((a, b) =>
          String(a.statistics_date).localeCompare(String(b.statistics_date))
          || a.impact_id - b.impact_id
        )
        .forEach(r => { latest[r.location_id] = r; });

      return {
        date,
        value: Object.values(latest)
          .reduce((sum, r) => sum + Number(r[metric] || 0), 0)
      };

    });

  }, [history, metric]);

  if (points.length < 2) {
    return <div className="impact-chart-empty">A trend needs reports from at least two different dates.</div>;
  }

  const W = 520, H = 190, P = 28;
  const max = Math.max(...points.map(p => p.value), 1);

  const x = (i) => P + (i * (W - 2 * P)) / (points.length - 1);
  const y = (v) => H - P - (v / max) * (H - 2 * P);

  return (
    <svg className="impact-line" viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Trend over time">
      <polyline
        fill="none" stroke="#0b3048" strokeWidth="2"
        points={points.map((p, i) => `${x(i)},${y(p.value)}`).join(" ")}
      />
      {points.map((p, i) => (
        <g key={p.date}>
          <circle cx={x(i)} cy={y(p.value)} r="3.5" fill="#347b69" />
          <text x={x(i)} y={y(p.value) - 8} fontSize="10" textAnchor="middle" fill="#0b3048">
            {num(p.value)}
          </text>
          <text x={x(i)} y={H - 8} fontSize="9" textAnchor="middle" fill="#687a7e">
            {String(p.date).slice(0, 10)}
          </text>
        </g>
      ))}
    </svg>
  );
}


export default function ImpactStatistics() {

  const { user } = useAuth();

  const role = String(user?.role || "").toLowerCase();

  // Coordinators and NGOs only ever receive their assigned disasters.
  const isScoped = ["coordinator", "ngo"].includes(role);

  const isAdmin = role === "admin";
  const canAdd = role === "admin" || role === "coordinator" || role === "ngo";

  const [disasters, setDisasters] = useState([]);
  const [disasterId, setDisasterId] = useState("");
  const [areaFilter, setAreaFilter] = useState("");
  const [areas, setAreas] = useState([]);
  const [areaRows, setAreaRows] = useState([]);
  const [summary, setSummary] = useState(null);
  const [history, setHistory] = useState([]);

  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const [showForm, setShowForm] = useState(false);
  const [form, setForm] = useState(emptyForm);

  const [trendMetric, setTrendMetric] = useState("deaths_count");
  const [barMetric, setBarMetric] = useState("affected_population");


  useEffect(() => {
    (async () => {
      try {
        const response = await apiRequest("/impact-statistics/disasters");
        setDisasters(response.data || []);
      } catch (err) {
        setError(err.message || "Unable to load disasters.");
      } finally {
        setLoading(false);
      }
    })();
  }, []);


  const loadDisaster = async (id) => {

    if (!id) {
      setAreas([]); setAreaRows([]); setSummary(null); setHistory([]);
      return;
    }

    try {

      setError("");

      const [areaResponse, stats, hist] = await Promise.all([
        apiRequest(`/impact-statistics/areas/${id}`),
        apiRequest(`/impact-statistics/${id}`),
        apiRequest(`/impact-statistics/${id}/history`)
      ]);

      setAreas(areaResponse.data || []);
      setAreaRows(stats.areas || []);
      setSummary(stats.summary || null);
      setHistory(hist.data || []);

    } catch (err) {
      setError(err.message || "Unable to load impact statistics.");
    }
  };

  const handleDisasterChange = async (e) => {
    const id = e.target.value;
    setDisasterId(id);
    setAreaFilter("");
    setShowForm(false);
    setNotice("");
    await loadDisaster(id);
  };

  // One assigned disaster: open it straight away instead of asking the user to pick.
  useEffect(() => {
    if (isScoped && disasters.length === 1 && !disasterId) handleDisasterChange({ target: { value: String(disasters[0].disaster_id) } });
  }, [isScoped, disasters, disasterId]);


  const visibleAreaRows = areaFilter
    ? areaRows.filter(r => String(r.location_id) === String(areaFilter))
    : areaRows;

  const visibleHistory = areaFilter
    ? history.filter(r => String(r.location_id) === String(areaFilter))
    : history;


  // ---------- form ----------
  const openAdd = (correcting = null) => {
    setError(""); setNotice("");
    setForm(correcting ? {
      location_id: String(correcting.location_id),
      deaths_count: String(correcting.deaths_count),
      injured_count: String(correcting.injured_count),
      missing_count: String(correcting.missing_count),
      rescued_count: String(correcting.rescued_count),
      affected_population: String(correcting.affected_population),
      statistics_date: String(correcting.statistics_date).slice(0, 16).replace(" ", "T"),
      source_name: correcting.source_name || "",
      source_reference: correcting.source_reference || "",
      notes: "",
      correction_of: String(correcting.impact_id)
    } : {
      ...emptyForm,
      location_id: areaFilter,
      statistics_date: todayLocal()
    });
    setShowForm(true);
  };

  const handleChange = (e) => {
    const { name, value } = e.target;
    setForm(previous => ({ ...previous, [name]: value }));
  };

  const handleSubmit = async (e) => {

    e.preventDefault();
    setError(""); setNotice("");

    if (!form.location_id) { setError("Select an affected area."); return; }
    if (!form.source_name.trim()) { setError("Source name is required."); return; }

    const body = {
      disaster_id: Number(disasterId),
      location_id: Number(form.location_id),
      statistics_date: form.statistics_date,
      source_name: form.source_name.trim(),
      source_reference: form.source_reference.trim() || null,
      notes: form.notes.trim() || null
    };

    if (form.correction_of) body.correction_of = Number(form.correction_of);

    FIELDS.forEach(([key]) => { body[key] = form[key] === "" ? 0 : form[key]; });

    try {
      setSaving(true);
      const response = await apiRequest("/impact-statistics", {
        method: "POST",
        body: JSON.stringify(body)
      });
      setNotice(response.message || "Saved.");
      setShowForm(false);
      await loadDisaster(disasterId);
    } catch (err) {
      setError(err.message || "Unable to save the report.");
    } finally {
      setSaving(false);
    }
  };

  const verify = async (row, status) => {

    if (!window.confirm(`Mark this report as ${STATUS_LABEL[status]}? This cannot be undone.`)) return;

    try {
      setError(""); setNotice("");
      const response = await apiRequest(`/impact-statistics/${row.impact_id}/verify`, {
        method: "PUT",
        body: JSON.stringify({ verification_status: status })
      });
      setNotice(response.message || "Updated.");
      await loadDisaster(disasterId);
    } catch (err) {
      setError(err.message || "Unable to update verification.");
    }
  };


  // ---------- tables ----------
  const areaColumns = [
    { key: "area_name", label: "Area" },
    ...FIELDS.map(([key, label]) => ({
      key, label,
      render: r => r.report ? num(r.report[key]) : "—"
    })),
    { key: "status", label: "Verification",
      render: r => r.report ? <Badge status={r.report.verification_status} /> : "No report yet" },
    { key: "statistics_date", label: "Figures as of",
      render: r => r.report ? fmtDate(r.report.statistics_date) : "—" }
  ];

  const historyColumns = [
    { key: "statistics_date", label: "Statistics date", render: r => fmtDate(r.statistics_date) },
    { key: "area_name", label: "Area" },
    { key: "deaths_count", label: "Deaths", render: r => num(r.deaths_count) },
    { key: "injured_count", label: "Injured", render: r => num(r.injured_count) },
    { key: "missing_count", label: "Missing", render: r => num(r.missing_count) },
    { key: "rescued_count", label: "Rescued", render: r => num(r.rescued_count) },
    { key: "affected_population", label: "Affected", render: r => num(r.affected_population) },
    { key: "verification_status", label: "Verification", render: r => <Badge status={r.verification_status} /> },
    { key: "source_name", label: "Source",
      render: r => (
        <span>
          {r.source_name}
          {r.source_reference && (
            /^https?:\/\//i.test(r.source_reference)
              ? <> · <a href={r.source_reference} target="_blank" rel="noreferrer">link</a></>
              : <> · {r.source_reference}</>
          )}
        </span>
      ) },
    { key: "verified_by_name", label: "Verified by",
      render: r => r.verified_by_name ? `${r.verified_by_name} (${fmtDate(r.verified_at)})` : "—" },
    { key: "reported_by_name", label: "Reported by",
      render: r => `${r.reported_by_name || "—"} (${fmtDate(r.reported_at)})` },
    { key: "notes", label: "Notes",
      render: r => {
        const text = (r.correction_of ? `[Correction of #${r.correction_of}] ` : "") + (r.notes || "");
        return text || "—";
      } },
    ...(isAdmin ? [{
      key: "actions", label: "Actions",
      render: r => (
        <div className="impact-actions">
          {r.verification_status === "unverified" && (
            <button type="button" onClick={() => verify(r, "partially_verified")}>Partially verify</button>
          )}
          {r.verification_status !== "verified" && (
            <button type="button" onClick={() => verify(r, "verified")}>Verify</button>
          )}
          <button type="button" onClick={() => openAdd(r)}>Correct</button>
        </div>
      )
    }] : [])
  ];


  const selected = disasters.find(d => String(d.disaster_id) === String(disasterId));

  return (

    <div className="module-page impact-page">

      <PageHeader
        title="Disaster Impact Statistics"
        description="Dated, source-attributed impact reports for each affected area. Current figures use the latest report per area."
        action={
          canAdd && disasterId && (
            <button type="button" className="module-primary-button" onClick={() => openAdd()}>
              + Add Impact Report
            </button>
          )
        }
      />

      {notice && <div className="impact-notice">{notice}</div>}
      {error && <div className="impact-error">{error}</div>}

      <SectionCard title="Select Disaster and Area">
        <div className="impact-filters">
          <label>
            Disaster
            {isScoped && disasters.length === 1 ? (<span style={{ display: "block", padding: "10px 12px", background: "#eef5f1", border: "1px solid #cfe0d8", borderRadius: 3, color: "#183746", fontSize: 14 }}><strong>Your assigned disaster:</strong> {`${disasters[0].disaster_type} (#${disasters[0].disaster_id}) — ${disasters[0].status}`}</span>) : (<select className="impact-select" value={disasterId} onChange={handleDisasterChange} disabled={loading}>
              <option value="">Select a disaster</option>
              {disasters.map(d => (
                <option key={d.disaster_id} value={String(d.disaster_id)}>
                  {d.disaster_type} (#{d.disaster_id}) — {d.status}
                </option>
              ))}
            </select>)}
          </label>

          <label>
            Affected area
            <select
              className="impact-select"
              value={areaFilter}
              onChange={(e) => setAreaFilter(e.target.value)}
              disabled={!disasterId}
            >
              <option value="">All affected areas</option>
              {areas.map(a => (
                <option key={a.location_id} value={String(a.location_id)}>
                  {a.location_name}{a.district ? `, ${a.district}` : ""}
                </option>
              ))}
            </select>
          </label>
        </div>
      </SectionCard>


      {disasterId && summary && (
        <SectionCard title={`Current figures — ${selected?.disaster_type || ""}`}>

          <StatGrid>
            {FIELDS.map(([key, label]) => (
              <StatCard key={key} label={label} value={num(summary[key])} note="Latest report per area" />
            ))}
          </StatGrid>

          <p className="impact-basis">
            {summary.areas_reported} of {summary.areas_total} affected area(s) have a report.
            {" "}Overall status:{" "}
            <strong>{summary.overall_status ? STATUS_LABEL[summary.overall_status] : "No reports yet"}</strong>.
            {" "}Figures marked Unverified are not confirmed official statistics.
            {" "}Affected population is a separate reported figure, not the sum of the other four.
          </p>

        </SectionCard>
      )}


      {showForm && (
        <SectionCard title={form.correction_of ? `Correction to report #${form.correction_of}` : "Add Impact Report"}>
          <form className="module-form impact-form" onSubmit={handleSubmit}>

            <label>
              Affected area *
              <select name="location_id" value={form.location_id} onChange={handleChange} required>
                <option value="">Select affected area</option>
                {areas.map(a => (
                  <option key={a.location_id} value={String(a.location_id)}>
                    {a.location_name}{a.district ? `, ${a.district}` : ""}
                  </option>
                ))}
              </select>
            </label>

            <label>
              Statistics date *
              <input type="datetime-local" name="statistics_date" value={form.statistics_date}
                     onChange={handleChange} max={todayLocal()} required />
            </label>

            {FIELDS.map(([key, label]) => (
              <label key={key}>
                {label}
                <input type="number" min="0" step="1" name={key} value={form[key]} onChange={handleChange} />
              </label>
            ))}

            <label>
              Source name *
              <input type="text" name="source_name" maxLength={150} value={form.source_name}
                     placeholder="e.g. District administration, NDMA" onChange={handleChange} required />
            </label>

            <label>
              Source reference
              <input type="text" name="source_reference" maxLength={255} value={form.source_reference}
                     placeholder="URL or document reference" onChange={handleChange} />
            </label>

            <label>
              Notes
              <textarea name="notes" rows={3} maxLength={1000} value={form.notes} onChange={handleChange} />
            </label>

            <p className="impact-note" style={{ gridColumn: "1 / -1" }}>
              New reports are saved as <strong>Unverified</strong>. Reports are never overwritten; a correction is saved as a new report.
            </p>

            <div className="impact-form-buttons">
              <button type="submit" className="module-primary-button" disabled={saving}>
                {saving ? "Saving..." : "Save report"}
              </button>
              <button type="button" onClick={() => setShowForm(false)} disabled={saving}>Cancel</button>
            </div>

          </form>
        </SectionCard>
      )}


      {disasterId && (
        <SectionCard title="Area-wise figures (latest report per area)">
          <DataTable
            columns={areaColumns}
            data={visibleAreaRows}
            rowKey="location_id"
            emptyMessage="No affected areas are linked to this disaster."
          />
        </SectionCard>
      )}


      {disasterId && (
        <SectionCard title="Charts">
          <div className="impact-charts">
            <div className="impact-chart-box">
              <h3>Trend over time (all areas, latest report per area)</h3>
              <select value={trendMetric} onChange={(e) => setTrendMetric(e.target.value)}>
                {FIELDS.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
              </select>
              <TrendLine history={history} metric={trendMetric} />
            </div>
            <div className="impact-chart-box">
              <h3>Area-wise comparison</h3>
              <select value={barMetric} onChange={(e) => setBarMetric(e.target.value)}>
                {FIELDS.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
              </select>
              <AreaBars rows={areaRows} metric={barMetric} />
            </div>
          </div>
        </SectionCard>
      )}


      {disasterId && (
        <SectionCard title="Report history (newest statistics date first)">
          <DataTable
            columns={historyColumns}
            data={visibleHistory}
            rowKey="impact_id"
            emptyMessage="No impact reports have been recorded for this disaster yet."
          />
        </SectionCard>
      )}

    </div>

  );

}
