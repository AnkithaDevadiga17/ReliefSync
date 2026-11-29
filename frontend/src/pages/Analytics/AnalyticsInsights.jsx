import { Component, useCallback, useEffect, useMemo, useRef, useState } from "react";
import L from "leaflet";
import "leaflet/dist/leaflet.css";

import {
  DataTable,
  SectionCard,
  StatCard,
  StatGrid,
  StatusBadge
} from "../../components/ModuleUI";
import { apiFetch, API_BASE_URL } from "../../services/api";

import "./AnalyticsInsights.css";

const TABS = [
  ["shelters", "Shelters"],
  ["inventory", "Inventory"],
  ["map", "Risk & area map"],
  ["forecast", "Resource demand (baseline)"]
];

const SHELTER_LABELS = {
  ok: "OK",
  watch: "Watch",
  shortage: "Shortage",
  no_shelter: "No shelter",
  no_operational_shelter: "None operational"
};

const STOCK_LABELS = { ok: "OK", low: "Low stock", unavailable: "Unavailable" };

const FORECAST_LABELS = {
  shortage: "Shortage",
  sufficient: "Sufficient",
  unit_mismatch: "Unit mismatch",
  no_population_data: "No population data"
};

const RISK_COLOURS = {
  low: "#347b69",
  medium: "#c58a1a",
  high: "#d2691e",
  critical: "#9b1c1c"
};

const OBSERVED_COLOURS = {
  ok: "#347b69",
  watch: "#c58a1a",
  shortage: "#b3402f",
  no_shelter: "#8a97a0",
  no_operational_shelter: "#8a97a0"
};

const fmt = (value) =>
  value === null || value === undefined
    ? "—"
    : Number(value).toLocaleString("en-IN");

// Keeps one broken payload from blanking the whole page.
class ViewBoundary extends Component {
  constructor(props) {
    super(props);
    this.state = { failed: false };
  }

  static getDerivedStateFromError() {
    return { failed: true };
  }

  componentDidCatch(error) {
    console.error("Analytics view failed to render:", error);
  }

  render() {
    if (this.state.failed) {
      return (
        <p className="insights-error">
          This analysis could not be displayed. Please reload the page or pick
          another tab.
        </p>
      );
    }
    return this.props.children;
  }
}

async function getJson(path) {
  const response = await apiFetch(`${API_BASE_URL}${path}`);
  const result = await response.json();
  if (!response.ok || !result.success) {
    throw new Error(result.message || "Request failed.");
  }
  return result;
}

function AnalyticsInsights() {
  const [tab, setTab] = useState("shelters");
  const [disasters, setDisasters] = useState([]);
  const [disasterId, setDisasterId] = useState("");
  const [data, setData] = useState(null);
  // The tab the current `data` was loaded for. Each tab's view expects a
  // different response shape, so data from another tab must never be rendered.
  const [dataTab, setDataTab] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const [days, setDays] = useState(7);
  const [household, setHousehold] = useState(5);
  const [coverage, setCoverage] = useState(100);

  const [layer, setLayer] = useState("observed");
  const [picked, setPicked] = useState(null);

  useEffect(() => {
    getJson("/impact-statistics/disasters")
      .then((result) => setDisasters(result.data || []))
      .catch(() => setDisasters([]));
  }, []);

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const query = new URLSearchParams();
      if (disasterId) query.set("disaster_id", disasterId);

      let path = "/analytics/shelters";
      if (tab === "inventory") path = "/analytics/inventory";
      if (tab === "map") path = "/analytics/geo";
      if (tab === "forecast") {
        path = "/analytics/forecast";
        query.set("days", days);
        query.set("household_size", household);
        query.set("coverage_pct", coverage);
      }
      const result = await getJson(`${path}?${query.toString()}`);
      setData(result);
      setDataTab(tab);
    } catch (err) {
      setData(null);
      setDataTab(null);
      setError(err.message || "Unable to load analytics.");
    } finally {
      setLoading(false);
    }
  }, [tab, disasterId, days, household, coverage]);

  useEffect(() => {
    load();
  }, [load]);

  const ready = !loading && data !== null && dataTab === tab;

  return (
    <SectionCard title="Detailed Analysis">
      <div className="insights-toolbar">
        <div className="insights-tabs" role="tablist">
          {TABS.map(([key, label]) => (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={tab === key}
              className={tab === key ? "insights-tab active" : "insights-tab"}
              onClick={() => { setTab(key); setPicked(null); }}
            >
              {label}
            </button>
          ))}
        </div>

        <label className="insights-field">
          Disaster
          <select value={disasterId} onChange={(e) => setDisasterId(e.target.value)}>
            <option value="">
              {tab === "forecast" ? "All open disasters" : "All disasters"}
            </option>
            {disasters.map((d) => (
              <option key={d.disaster_id} value={d.disaster_id}>
                #{d.disaster_id} · {d.disaster_type} ({d.status})
              </option>
            ))}
          </select>
        </label>
      </div>

      {error && <p className="insights-error">{error}</p>}
      {(loading || (!ready && !error)) && <p className="insights-muted">Loading…</p>}

      <ViewBoundary key={tab}>
      {ready && tab === "shelters" && <ShelterView data={data} />}
      {ready && tab === "inventory" && <InventoryView data={data} />}
      {ready && tab === "map" && (
        <MapView
          data={data}
          layer={layer}
          setLayer={setLayer}
          picked={picked}
          setPicked={setPicked}
        />
      )}
      {tab === "forecast" && (
        <ForecastControls
          days={days} setDays={setDays}
          household={household} setHousehold={setHousehold}
          coverage={coverage} setCoverage={setCoverage}
        />
      )}
      {ready && tab === "forecast" && <ForecastView data={data} />}
      </ViewBoundary>
    </SectionCard>
  );
}


// ------------------------------------------------------------------ shelters

function ShelterView({ data }) {
  const rows = data.data || [];
  const totals = rows.reduce(
    (t, r) => ({
      capacity: t.capacity + r.capacity,
      occupied: t.occupied + r.occupied,
      available: t.available + r.available,
      flagged: t.flagged + (["shortage", "no_shelter", "no_operational_shelter"].includes(r.status) ? 1 : 0)
    }),
    { capacity: 0, occupied: 0, available: 0, flagged: 0 }
  );

  const columns = [
    { key: "area_name", label: "Affected area",
      render: (r) => `${r.area_name}${r.district ? `, ${r.district}` : ""}` },
    { key: "disaster_type", label: "Disaster",
      render: (r) => `#${r.disaster_id} ${r.disaster_type}` },
    { key: "shelters", label: "Shelters" },
    { key: "capacity", label: "Capacity", render: (r) => fmt(r.capacity) },
    { key: "occupied", label: "Occupied", render: (r) => fmt(r.occupied) },
    { key: "available", label: "Available", render: (r) => fmt(r.available) },
    { key: "occupancy_pct", label: "Occupancy",
      render: (r) => (r.occupancy_pct === null ? "—" : `${r.occupancy_pct}%`) },
    { key: "status", label: "Status",
      render: (r) => <StatusBadge status={SHELTER_LABELS[r.status] || r.status} /> }
  ];

  return (
    <>
      <StatGrid>
        <StatCard label="Total capacity" value={fmt(totals.capacity)} />
        <StatCard label="Occupied" value={fmt(totals.occupied)} />
        <StatCard label="Available" value={fmt(totals.available)} />
        <StatCard label="Areas needing attention" value={totals.flagged}
          note={`Shortage at ${data.thresholds.shortage_pct}% occupancy or more`} />
      </StatGrid>
      <DataTable columns={columns} data={rows}
        rowKey="key"
        emptyMessage="No affected areas are linked to the selected disaster." />
      <p className="insights-muted">{data.note}</p>
    </>
  );
}


// ----------------------------------------------------------------- inventory

function InventoryView({ data }) {
  const areaCols = [
    { key: "area_name", label: "Affected area",
      render: (r) => `${r.area_name}${r.district ? `, ${r.district}` : ""}` },
    { key: "items", label: "Items" },
    { key: "available_units", label: "Units available", render: (r) => fmt(r.available_units) },
    { key: "allocated_open_units", label: "Units allocated (open)", render: (r) => fmt(r.allocated_open_units) },
    { key: "low_stock", label: "Low stock" },
    { key: "unavailable", label: "Unavailable" }
  ];

  const itemCols = [
    { key: "resource_name", label: "Item" },
    { key: "category", label: "Category" },
    { key: "available", label: "Available",
      render: (r) => `${fmt(r.available)} ${r.unit}` },
    { key: "allocated_open", label: "Allocated (open)", render: (r) => fmt(r.allocated_open) },
    { key: "delivered", label: "Delivered", render: (r) => fmt(r.delivered) },
    { key: "minimum_stock", label: "Minimum", render: (r) => fmt(r.minimum_stock) },
    { key: "stock_status", label: "Status",
      render: (r) => <StatusBadge status={STOCK_LABELS[r.stock_status]} /> }
  ];

  const flagged = data.items.filter((i) => i.stock_status !== "ok");

  return (
    <>
      <h4 className="insights-sub">By affected area</h4>
      <DataTable columns={areaCols} data={data.areas} rowKey="area_id"
        emptyMessage="No affected areas are linked to the selected disaster." />
      <h4 className="insights-sub">Low-stock and unavailable items</h4>
      <DataTable columns={itemCols} data={flagged} rowKey="resource_id"
        emptyMessage="No low-stock or unavailable items." />
      <h4 className="insights-sub">All items</h4>
      <DataTable columns={itemCols} data={data.items} rowKey="resource_id"
        emptyMessage="No inventory recorded for these areas." />
      <p className="insights-muted">{data.note}</p>
    </>
  );
}


// ----------------------------------------------------------------------- map

const MAP_LEGEND = {
  observed: [
    ["ok", "OK"], ["watch", "Watch"], ["shortage", "Shortage"],
    ["no_operational_shelter", "No operational shelter / no shelter data"]
  ],
  predicted: [
    ["low", "Low"], ["medium", "Medium"], ["high", "High"], ["critical", "Critical"]
  ]
};

// Real OpenStreetMap map (same Leaflet setup as the Home and Dashboard pages).
function AreaLeafletMap({ points, layer, picked, onPick }) {
  const elementRef = useRef(null);
  const mapRef = useRef(null);
  const groupRef = useRef(null);
  const [tileMessage, setTileMessage] = useState("Loading OpenStreetMap tiles…");

  // Create the map once. Use the official single-host OSM tile URL.
  useEffect(() => {
    if (!elementRef.current) return undefined;

    const map = L.map(elementRef.current, {
      scrollWheelZoom: false,
      zoomControl: true,
      preferCanvas: false
    }).setView([22.5, 79], 4.5);

    let loadedTiles = 0;
    let failedTiles = 0;
    const tiles = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      minZoom: 2,
      maxZoom: 19,
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>',
      // Let the browser honour the tile server's normal cache headers.
      keepBuffer: 2
    });

    tiles.on("tileload", () => {
      loadedTiles += 1;
      if (loadedTiles === 1) {
        setTileMessage("Map tiles loaded from OpenStreetMap.");
      }
    });

    tiles.on("tileerror", () => {
      failedTiles += 1;
      if (loadedTiles === 0 && failedTiles >= 3) {
        setTileMessage("Map tiles could not be loaded. Check your internet connection, firewall, or browser extensions and reload this page.");
      }
    });

    tiles.addTo(map);
    groupRef.current = L.featureGroup().addTo(map);
    mapRef.current = map;

    // Analytics is displayed in a tab, so Leaflet may initially measure a
    // hidden/transitioning container. Recalculate its size when it becomes visible.
    const timer = window.setTimeout(() => map.invalidateSize({ pan: false }), 100);
    let resizeObserver;
    if (typeof ResizeObserver !== "undefined") {
      resizeObserver = new ResizeObserver(() => map.invalidateSize({ pan: false }));
      resizeObserver.observe(elementRef.current);
    }

    return () => {
      window.clearTimeout(timer);
      if (resizeObserver) resizeObserver.disconnect();
      map.remove();
      mapRef.current = null;
      groupRef.current = null;
    };
  }, []);

  // Zoom to the areas only when the set of areas changes (not on every click).
  useEffect(() => {
    const map = mapRef.current;
    const group = groupRef.current;
    if (!map || !group || points.length === 0) return;
    const bounds = L.latLngBounds(points.map((p) => [p.latitude, p.longitude]));
    map.fitBounds(bounds, { padding: [50, 50], maxZoom: 9 });
  }, [points]);

  // Draw the markers for the chosen layer.
  useEffect(() => {
    const group = groupRef.current;
    if (!group) return;
    group.clearLayers();

    points.forEach((p) => {
      const key = `${p.disaster_id}-${p.area_id}`;
      const risk = p.predicted ? p.predicted.risk_level : null;
      const observed = layer === "observed";
      const colour = observed
        ? OBSERVED_COLOURS[p.observed.shelter_status] || "#8a97a0"
        : risk ? RISK_COLOURS[risk] : "#c9d2cd";
      const label = observed
        ? SHELTER_LABELS[p.observed.shelter_status] || p.observed.shelter_status
        : risk
          ? `${risk} risk (${p.predicted.prediction_type === "model" ? "model" : "desk review"})`
          : "no prediction";

      const marker = L.circleMarker([p.latitude, p.longitude], {
        radius: picked === key ? 14 : 10,
        color: "#0b3048",
        weight: picked === key ? 3 : 2,
        fillColor: colour,
        fillOpacity: observed ? 0.9 : 0.55,
        dashArray: observed ? null : "4 3"
      });

      // Built with DOM nodes (not HTML strings) so names are never injected as markup.
      const tip = document.createElement("div");
      const name = document.createElement("strong");
      name.textContent = `${p.area_name} · #${p.disaster_id} ${p.disaster_type}`;
      const status = document.createElement("div");
      status.textContent = label;
      tip.append(name, status);
      marker.bindTooltip(tip, { direction: "top", offset: [0, -8] });

      marker.on("click", () => onPick(key));
      group.addLayer(marker);
    });
  }, [points, layer, picked, onPick]);

  return (
    <div className="insights-map-wrap">
      <div
        ref={elementRef}
        className="insights-leaflet-map"
        role="application"
        aria-label="Interactive map of affected areas"
      />
      <p className="insights-map-status" aria-live="polite">{tileMessage}</p>
    </div>
  );
}

function hasValidCoordinates(point) {
  const lat = point.latitude;
  const lng = point.longitude;
  return lat !== null && lat !== undefined && lat !== "" &&
    lng !== null && lng !== undefined && lng !== "" &&
    Number.isFinite(Number(lat)) && Number.isFinite(Number(lng)) &&
    Number(lat) >= -90 && Number(lat) <= 90 &&
    Number(lng) >= -180 && Number(lng) <= 180;
}

function MapView({ data, layer, setLayer, picked, setPicked }) {
  const all = useMemo(() => data.data || [], [data]);
  const located = useMemo(() => all.filter(hasValidCoordinates), [all]);
  const missing = all.filter((p) => !hasValidCoordinates(p));
  const selected = all.find((p) => `${p.disaster_id}-${p.area_id}` === picked) || null;

  return (
    <>
      <div className="insights-layers" role="radiogroup" aria-label="Map layer">
        <label>
          <input type="radio" checked={layer === "observed"} onChange={() => setLayer("observed")} />
          Observed (recorded data)
        </label>
        <label>
          <input type="radio" checked={layer === "predicted"} onChange={() => setLayer("predicted")} />
          Predicted risk (stored rows, shown separately)
        </label>
      </div>

      {located.length === 0 ? (
        <p className="insights-muted">
          None of the affected areas in this view have latitude/longitude
          recorded, so they cannot be drawn on the map.
        </p>
      ) : (
        <AreaLeafletMap points={located} layer={layer} picked={picked} onPick={setPicked} />
      )}

      <div className="insights-legend" aria-label="Map legend">
        {MAP_LEGEND[layer].map(([key, text]) => (
          <span key={key}>
            <i style={{
              background: (layer === "observed" ? OBSERVED_COLOURS : RISK_COLOURS)[key],
              opacity: layer === "observed" ? 1 : 0.6,
              borderStyle: layer === "observed" ? "solid" : "dashed"
            }} />
            {text}
          </span>
        ))}
        {layer === "predicted" && (
          <span><i style={{ background: "#c9d2cd", borderStyle: "dashed" }} />No prediction</span>
        )}
      </div>
      <p className="insights-muted">
        Solid circles are observed data; dashed circles are predictions (not
        confirmed). Click a circle for details.
      </p>

      {selected && <AreaDetail point={selected} />}

      {missing.length > 0 && (
        <p className="insights-muted">
          Not drawn (no coordinates recorded): {missing.map((p) => p.area_name).join(", ")}.
        </p>
      )}
      <p className="insights-muted">{data.legend_note}</p>
    </>
  );
}

function AreaDetail({ point }) {
  const o = point.observed;
  const pr = point.predicted;
  const impact = o.latest_impact;
  return (
    <div className="insights-detail">
      <h4>{point.area_name} · #{point.disaster_id} {point.disaster_type}</h4>
      <div className="insights-detail-grid">
        <div>
          <h5>Observed</h5>
          <ul>
            <li>Shelter occupancy: {o.shelter_occupancy_pct === null ? "no shelter data" : `${o.shelter_occupied}/${o.shelter_capacity} (${o.shelter_occupancy_pct}%)`}</li>
            <li>Low or unavailable stock items: {o.low_or_unavailable_items}</li>
            {impact ? (
              <li>
                Impact report {impact.statistics_date} ({impact.verification_status}
                {impact.source_name ? `, ${impact.source_name}` : ""}): deaths {fmt(impact.deaths)},
                injured {fmt(impact.injured)}, missing {fmt(impact.missing)},
                affected {fmt(impact.affected_population)}
              </li>
            ) : (
              <li>No impact report recorded</li>
            )}
          </ul>
        </div>
        <div>
          <h5>Predicted (not confirmed)</h5>
          {pr ? (
            <ul>
              <li>Risk: {pr.risk_level}{pr.risk_score !== null ? ` (score ${pr.risk_score})` : ""}</li>
              <li>Source: {pr.prediction_type === "model" ? `model ${pr.model_version}` : `desk review ${pr.model_version || ""} — not model output`}</li>
              <li>Contributing factors: {pr.factors || "not recorded"}</li>
              <li>Recorded: {pr.predicted_at}</li>
            </ul>
          ) : (
            <p className="insights-muted">No risk prediction stored for this area.</p>
          )}
        </div>
      </div>
    </div>
  );
}


// ------------------------------------------------------------------ forecast

function ForecastControls({ days, setDays, household, setHousehold, coverage, setCoverage }) {
  const num = (setter, min, max) => (e) => {
    const v = Number(e.target.value);
    if (!Number.isNaN(v)) setter(Math.min(max, Math.max(min, v)));
  };
  return (
    <div className="insights-controls">
      <label className="insights-field">Planning period (days)
        <input type="number" min="1" max="90" value={days} onChange={num(setDays, 1, 90)} />
      </label>
      <label className="insights-field">People per household
        <input type="number" min="1" max="20" value={household} onChange={num(setHousehold, 1, 20)} />
      </label>
      <label className="insights-field">Share of population needing aid (%)
        <input type="number" min="1" max="100" value={coverage} onChange={num(setCoverage, 1, 100)} />
      </label>
    </div>
  );
}

function ForecastView({ data }) {
  const rows = data.data || [];
  return (
    <>
      <div className="insights-banner" role="note">
        <strong>Baseline estimate — not a machine-learning forecast.</strong>{" "}
        {data.method.notice}
      </div>

      {rows.length === 0 && (
        <p className="insights-muted">No open disaster areas in your scope.</p>
      )}

      {rows.map((row) => (
        <div className="insights-forecast-card" key={`${row.disaster_id}-${row.area_id}`}>
          <div className="insights-forecast-head">
            <div>
              <h4>{row.area_name} · #{row.disaster_id} {row.disaster_type}</h4>
              <p className="insights-muted">
                {fmt(row.people)} people / {fmt(row.households)} households ·
                basis: {row.population_basis_detail}
              </p>
            </div>
            {row.priority_rank && (
              <span className="insights-priority">Priority {row.priority_rank}</span>
            )}
          </div>
          <DataTable
            rowKey="key"
            data={row.items}
            columns={[
              { key: "label", label: "Relief item" },
              { key: "rule", label: "Planning rule" },
              { key: "required", label: "Estimated need",
                render: (r) => (r.required === undefined ? "—" : `${fmt(r.required)} ${r.unit || ""}`) },
              { key: "available", label: "In stock",
                render: (r) => (r.available === undefined ? "—" : fmt(r.available)) },
              { key: "shortfall", label: "Additional stock needed",
                render: (r) => (r.shortfall === undefined ? "—" : fmt(r.shortfall)) },
              { key: "status", label: "Status",
                render: (r) => <StatusBadge status={FORECAST_LABELS[r.status] || r.status} /> }
            ]}
          />
          {row.not_estimated.length > 0 && (
            <p className="insights-muted">
              No estimate (no per-person norm): {row.not_estimated.map(
                (n) => `${n.resource_name} — ${fmt(n.available)} ${n.unit} in stock`).join("; ")}.
            </p>
          )}
        </div>
      ))}

      <details className="insights-norms">
        <summary>Planning norms and sources</summary>
        <ul>
          {data.method.norms.map((n) => (
            <li key={n.label}><strong>{n.label}:</strong> {n.rule} — <em>{n.source}</em></li>
          ))}
        </ul>
        <p className="insights-muted">{data.method.not_estimated}</p>
      </details>
    </>
  );
}

export default AnalyticsInsights;
