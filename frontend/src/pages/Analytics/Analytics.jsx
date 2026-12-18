import { useCallback, useEffect, useRef, useState } from "react";

import {
  DataTable,
  PageHeader,
  SectionCard,
  StatGrid,
  StatCard,
  StatusBadge
} from "../../components/ModuleUI";

import "../../styles/Modules.css";
import "./Analytics.css";
import AnalyticsInsights from "./AnalyticsInsights";
import { apiFetch, API_BASE_URL } from "../../services/api";

const API = API_BASE_URL;

const SOURCE_ORDER = [
  ["trained_model", "Trained ML model"],
  ["desk_review", "Desk-reviewed / manual"],
  ["unverified", "Unverified source"]
];

const show = (value) =>
  value === null || value === undefined
    ? "Not available"
    : Number(value).toLocaleString("en-IN");

function ScopeNote({ children }) {
  return <p className="analytics-scope-note">{children}</p>;
}


function Analytics() {

  // The selected disaster belongs to the whole page, so the overview, the
  // shelter figures, the risk sections and the analysis tabs always agree.
  const [disasterId, setDisasterId] = useState("");
  const [refreshToken, setRefreshToken] = useState(0);

  const [summary, setSummary] = useState(null);
  const [predictionData, setPredictionData] = useState(null);

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const [lastUpdated, setLastUpdated] = useState(null);

  // Only the newest request may update the screen.
  const requestSeq = useRef(0);


  // --------------------------------
  // LOAD ANALYTICS DATA
  // --------------------------------

  const loadAnalytics = useCallback(async () => {

    const seq = ++requestSeq.current;

    try {

      setLoading(true);
      setError("");

      const query = disasterId
        ? `?disaster_id=${encodeURIComponent(disasterId)}`
        : "";

      const [summaryResponse, predictionResponse] =
        await Promise.all([
          apiFetch(`${API}/analytics/summary${query}`),
          apiFetch(`${API}/risk-predictions${query}`)
        ]);

      const summaryResult = await summaryResponse.json();
      const predictionResult = await predictionResponse.json();

      if (seq !== requestSeq.current) return;

      if (!summaryResponse.ok || !summaryResult.success) {
        throw new Error(
          summaryResult.message || "Unable to load dashboard statistics."
        );
      }

      if (!predictionResponse.ok || !predictionResult.success) {
        throw new Error(
          predictionResult.message || "Unable to load prediction history."
        );
      }

      setSummary(summaryResult.data);
      setPredictionData(predictionResult);
      setLastUpdated(new Date());

    } catch (err) {

      if (seq !== requestSeq.current) return;

      setSummary(null);
      setPredictionData(null);
      setError(err.message);

    } finally {

      if (seq === requestSeq.current) setLoading(false);

    }
  }, [disasterId]);


  useEffect(() => {
    Promise.resolve().then(loadAnalytics);
  }, [loadAnalytics]);


  // Refresh Data reloads this page's figures AND every section inside the
  // analysis tabs.
  const refreshAll = () => {
    setRefreshToken((token) => token + 1);
    loadAnalytics();
  };


  // --------------------------------
  // FORMAT DATE
  // --------------------------------

  const formatDate = (value) => {

    if (!value) return "—";

    const date = new Date(value);

    if (Number.isNaN(date.getTime())) return value;

    return date.toLocaleDateString("en-IN", {
      day: "2-digit",
      month: "short",
      year: "numeric"
    });

  };


  // --------------------------------
  // PREPARE RISK PREDICTION TABLE
  // --------------------------------

  const predictions = predictionData?.data || [];

  const predictionRows = predictions.map(prediction => ({

    id: `P${String(prediction.prediction_id).padStart(3, "0")}`,

    disaster: prediction.disaster_type,

    location: prediction.location_name || "Unknown",

    district: prediction.district || "—",

    risk: prediction.risk_level,

    score: prediction.risk_score === null
      ? "—"
      : `${Number(prediction.risk_score).toFixed(2)}%`,

    source: prediction.provenance_label || "Unverified source",

    sourceKey: prediction.provenance || "unverified",

    synthetic: Boolean(prediction.synthetic_data),

    version: prediction.model_version || "Not recorded",

    date: formatDate(prediction.predicted_at)

  }));


  const predictionColumns = [

    { key: "id", label: "Prediction ID" },

    { key: "disaster", label: "Disaster Type" },

    { key: "location", label: "Location" },

    { key: "district", label: "District" },

    {
      key: "risk",
      label: "Risk Level",
      render: row => (
        <StatusBadge status={row.risk} />
      )
    },

    { key: "score", label: "Risk Score" },

    {
      key: "source",
      label: "How it was made",
      render: row => (
        <>
          <StatusBadge status={row.source} />
          {row.synthetic && (
            <small> Trained on sample (synthetic) data</small>
          )}
        </>
      )
    },

    { key: "version", label: "Recorded version" },

    { key: "date", label: "Predicted Date" }

  ];


  // The figures on screen must belong to the disaster that is selected now.
  const summaryMatches = Boolean(summary)
    && String(summary.scope?.disaster_id ?? "") === String(disasterId);

  const labels = summary?.scope?.labels || {};
  const shelters = summary?.shelters;
  const occupancyPct = (
    shelters
    && shelters.total_capacity > 0
    && shelters.occupied !== null
  )
    ? Math.min(100, (Number(shelters.occupied) / Number(shelters.total_capacity)) * 100)
    : null;


  // --------------------------------
  // HANDLE LOADING
  // --------------------------------

  if (loading && !summary) {

    return (
      <div className="module-page">
        <PageHeader
          title="Analytics & Forecasting"
          description="View operational statistics and risk prediction history."
        />
        <p>Loading analytics...</p>
      </div>
    );

  }


  return (

    <div className="module-page">

      <PageHeader
        title="Analytics & Forecasting"
        description="Monitor disaster response activities and review risk prediction records."
        action={
          <button
            type="button"
            className="module-primary-button"
            onClick={refreshAll}
            disabled={loading}
          >
            {loading ? "Refreshing..." : "Refresh Data"}
          </button>
        }
      />


      {error && (
        <p className="analytics-error">{error}</p>
      )}


      {/* Map, AI risk model and forecasts come first */}
      <AnalyticsInsights
        disasterId={disasterId}
        onDisasterChange={setDisasterId}
        refreshToken={refreshToken}
      />


      {summary && !summaryMatches && (
        <p className="analytics-scope-note" role="status">
          Updating the figures for the selected disaster…
        </p>
      )}


      {summary && summaryMatches && (

        <>

          {/* DISASTER OVERVIEW */}
          <SectionCard title="Disaster Overview">

            <ScopeNote>
              {summary.scope?.note}
              {summary.selected_disaster
                ? `: ${summary.selected_disaster.disaster_type} (${summary.selected_disaster.status}, ${summary.selected_disaster.severity || "severity not set"})`
                : ""}
            </ScopeNote>

            <StatGrid>

              {summary.selected_disaster ? (
                <>
                  <StatCard
                    label="Selected disaster"
                    value={`#${summary.selected_disaster.disaster_id} ${summary.selected_disaster.disaster_type}`}
                  />

                  <StatCard
                    label="Affected areas"
                    value={show(summary.affected_areas)}
                    note="Areas linked to this disaster"
                  />

                  <StatCard
                    label="Shelter records"
                    value={show(shelters.total)}
                    note="Verified shelters in those areas"
                  />

                  <StatCard
                    label="Shelters open now"
                    value={show(shelters.operational)}
                  />
                </>
              ) : (
                <>
                  <StatCard
                    label="Total Disasters"
                    value={show(summary.disasters.total || 0)}
                  />

                  <StatCard
                    label="Active Disasters"
                    value={show(summary.disasters.active || 0)}
                  />

                  <StatCard
                    label="Critical Disasters"
                    value={show(summary.disasters.critical || 0)}
                  />

                  <StatCard
                    label="Affected areas"
                    value={show(summary.affected_areas)}
                    note="Linked to any disaster you can access"
                  />
                </>
              )}

            </StatGrid>

          </SectionCard>


          {/* SHELTER STATISTICS */}
          <SectionCard title="Shelter Capacity Overview">

            <ScopeNote>{labels.shelters}</ScopeNote>

            <StatGrid>

              <StatCard
                label="Shelter records"
                value={show(shelters.total)}
                note="All verified shelters, including closed ones"
              />

              <StatCard
                label="Operational shelters"
                value={show(shelters.operational)}
                note={`${show(shelters.closed)} temporarily closed`}
              />

              <StatCard
                label="Usable capacity"
                value={show(shelters.total_capacity)}
                note="Closed shelters are not counted"
              />

              <StatCard
                label="People staying in shelters"
                value={show(shelters.occupied)}
              />

              <StatCard
                label="Available spaces"
                value={show(shelters.available)}
              />

            </StatGrid>

            <div className="analytics-capacity">

              <div className="analytics-capacity-heading">
                <span>Overall Shelter Occupancy</span>

                <strong>
                  {occupancyPct === null
                    ? "Not available"
                    : `${occupancyPct.toFixed(1)}%`}
                </strong>
              </div>

              <div className="analytics-progress-track">

                <div
                  className="analytics-progress-fill"
                  style={{ width: `${occupancyPct || 0}%` }}
                />

              </div>

            </div>

            {!shelters.data_complete && (
              <p className="analytics-error">
                Some shelter records are missing capacity or occupancy, so the
                totals are not shown instead of showing a wrong number.
              </p>
            )}

            {(shelters.warnings || []).length > 0 && (
              <details className="analytics-warning-details">
                <summary>
                  {shelters.warnings.length} shelter record note(s)
                </summary>
                <ul>
                  {shelters.warnings.map((warning) => (
                    <li key={warning}>{warning}</li>
                  ))}
                </ul>
              </details>
            )}

          </SectionCard>


          {/* STOCK LEVELS */}
          <SectionCard title="Resource Stock Levels">

            <ScopeNote>{labels.resources}</ScopeNote>

            <StatGrid>

              <StatCard
                label="Stock records"
                value={show(summary.resources.total || 0)}
              />

              <StatCard
                label="Below minimum stock"
                value={show(summary.resources.low_stock || 0)}
                note="At or below the minimum level set for that item"
              />

              <StatCard
                label="Out of stock"
                value={show(summary.resources.out_of_stock || 0)}
              />

            </StatGrid>

            <p className="analytics-source-line">
              "Below minimum stock" is different from "Short of estimated
              demand". The second one is on the Resource demand tab and
              compares stock with the people who need support over the
              planning period.
            </p>

          </SectionCard>


          {/* VOLUNTEERS AND DONATIONS */}
          <SectionCard title="Volunteers & Donations">

            <ScopeNote>
              {labels.volunteers}. {labels.donations}.
            </ScopeNote>

            <StatGrid>

              <StatCard
                label="Total Volunteers"
                value={show(summary.volunteers.total || 0)}
              />

              <StatCard
                label="Available Volunteers"
                value={show(summary.volunteers.available || 0)}
              />

              <StatCard
                label="Total Donations"
                value={show(summary.donations.total || 0)}
              />

              <StatCard
                label="Pending Donations"
                value={show(summary.donations.pending || 0)}
              />

            </StatGrid>

          </SectionCard>


          {/* DONATIONS AND ALLOCATIONS */}
          <SectionCard title="Resource Transfers & Volunteer Tasks">

            <ScopeNote>
              {labels.allocations}. {labels.assignments}.
            </ScopeNote>

            <StatGrid>

              <StatCard
                label="Allocation Requests"
                value={show(summary.allocations.total || 0)}
              />

              <StatCard
                label="Pending Allocations"
                value={show(summary.allocations.pending || 0)}
              />

              <StatCard
                label="Active Volunteer Tasks"
                value={show(summary.assignments.active || 0)}
              />

              <StatCard
                label="Completed Volunteer Tasks"
                value={show(summary.assignments.completed || 0)}
              />

            </StatGrid>

          </SectionCard>


          {/* RISK PREDICTION SUMMARY */}
          <SectionCard title="Risk Prediction Summary">

            <ScopeNote>{labels.risk}</ScopeNote>

            <StatGrid>

              {["low", "medium", "high", "critical"].map(level => {

                const item = summary.risk_summary.find(
                  r => r.risk_level === level
                );

                return (

                  <StatCard
                    key={level}
                    label={`${level.charAt(0).toUpperCase()}${level.slice(1)} Risk`}
                    value={item ? item.total : 0}
                  />

                );

              })}

            </StatGrid>

            <p className="analytics-source-line">
              How these were made:{" "}
              {SOURCE_ORDER.map(([key, label]) =>
                `${label}: ${show(summary.risk_sources?.[key] || 0)}`
              ).join(" · ")}
            </p>

          </SectionCard>


          {/* PREDICTION HISTORY */}
          <SectionCard title="Risk Prediction History">

            <ScopeNote>
              {predictionData?.scope?.label}. {predictionData?.note}
            </ScopeNote>

            {predictions.length === 0 ? (

              <p className="analytics-empty">
                {disasterId
                  ? "No risk predictions have been saved for this disaster."
                  : "No risk predictions have been recorded yet."}
              </p>

            ) : (

              <DataTable
                columns={predictionColumns}
                data={predictionRows}
                rowKey="id"
                emptyMessage="No predictions found."
              />

            )}

          </SectionCard>



          {lastUpdated && (

            <p className="analytics-updated">
              Last refreshed: {lastUpdated.toLocaleTimeString("en-IN")}
            </p>

          )}

        </>

      )}

    </div>

  );

}

export default Analytics;
