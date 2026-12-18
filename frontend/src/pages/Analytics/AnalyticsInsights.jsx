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
import { apiFetch, API_BASE_URL, apiRequest } from "../../services/api";
import { useAuth } from "../../context/AuthContext";

import RiskModelPanel from "./RiskModelPanel";
import "./AnalyticsInsights.css";

const TABS = [
  ["map", "Risk & area map"],
  ["model", "AI risk model"],
  ["forecast", "Resource demand (baseline)"],
  ["shelters", "Shelters"],
  ["inventory", "Inventory"]
];

const SHELTER_LABELS = {
  ok: "OK",
  watch: "Watch",
  shortage: "Shortage",
  no_shelter: "No shelter",
  no_operational_shelter: "None operational",
  incomplete_data: "Incomplete data"
};

const STOCK_LABELS = {
  ok: "OK",
  low: "Below minimum stock",
  unavailable: "Out of stock"
};

const PROVENANCE_TEXT = {
  trained_model: "Trained ML model",
  desk_review: "Desk-reviewed / manual (not model output)",
  unverified: "Unverified source"
};

const POPULATION_BASIS_TEXT = {
  shelter_occupancy: "Based on people staying in shelters",
  impact_report: "Based on the latest impact report",
  verified_zero: "Verified figure of zero",
  incomplete_shelter_data: "Shelter records are incomplete",
  invalid_population_data: "Population record is invalid",
  missing_population_source: "Population information is missing"
};

const FORECAST_LABELS = {
  shortage: "Shortage",
  sufficient: "Sufficient",
  potential_surplus: "Potential Surplus",
  unit_mismatch: "Unit mismatch",
  no_population_data: "Population information is missing",
  incomplete_shelter_data: "Shelter records are incomplete",
  inventory_missing: "Inventory not recorded",
  ambiguous_inventory: "Ambiguous inventory mapping",
  select_disaster: "Select one disaster"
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
  incomplete_data: "#c58a1a",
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

function AnalyticsInsights({ disasterId = "", onDisasterChange, refreshToken = 0 }) {
  const { user } = useAuth();
  const canManageTransfers = ["admin", "coordinator", "ngo"].includes(
    user?.role?.toLowerCase()
  );
  const [tab, setTab] = useState("map");
  const [disasters, setDisasters] = useState([]);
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
  const selectedDisaster = disasters.find(
    (disaster) => String(disaster.disaster_id) === String(disasterId)
  );

  useEffect(() => {
    getJson("/impact-statistics/disasters")
      .then((result) => setDisasters(result.data || []))
      .catch(() => setDisasters([]));
  }, [refreshToken]);

  // Only the newest request may update the screen, so a slow answer for a
  // disaster that is no longer selected can never overwrite the current one.
  const requestSeq = useRef(0);

  const load = useCallback(async () => {
    const seq = ++requestSeq.current;
    setLoading(true);
    setError("");
    try {
      const query = new URLSearchParams();
      if (disasterId) query.set("disaster_id", disasterId);

      let path = "/analytics/shelters";
      if (tab === "inventory") path = "/analytics/inventory";
      if (tab === "map") path = "/analytics/geo";
      if (tab === "model") path = "/analytics/model-status";
      if (tab === "forecast") {
        path = "/analytics/forecast";
        query.set("days", days);
        query.set("household_size", household);
        query.set("coverage_pct", coverage);
      }
      const result = await getJson(`${path}?${query.toString()}`);
      if (seq !== requestSeq.current) return;
      setData(result);
      setDataTab(tab);
    } catch (err) {
      if (seq !== requestSeq.current) return;
      setData(null);
      setDataTab(null);
      setError(err.message || "Unable to load analytics.");
    } finally {
      if (seq === requestSeq.current) setLoading(false);
    }
  }, [tab, disasterId, days, household, coverage, refreshToken]);

  useEffect(() => {
    Promise.resolve().then(load);
  }, [load]);

  const ready = !loading && data !== null && dataTab === tab;

  return (
    <SectionCard title="Disaster response intelligence">
      <header className="insights-context-header">
        <div>
          <span className="insights-eyebrow">Current operating picture</span>
          <h3>
            {selectedDisaster
              ? `#${selectedDisaster.disaster_id} · ${selectedDisaster.disaster_type}`
              : tab === "forecast" ? "All open disasters" : "All disasters"}
          </h3>
          <p>
            {selectedDisaster
              ? "Analysis is scoped to this disaster and its linked affected areas."
              : "Choose one disaster for stock-aware demand and redistribution analysis."}
          </p>
        </div>
        {selectedDisaster && (
          <div className="insights-context-tags">
            <StatusBadge status={selectedDisaster.status} />
            {selectedDisaster.severity && (
              <StatusBadge status={selectedDisaster.severity} />
            )}
          </div>
        )}
      </header>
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
          <select value={disasterId} onChange={(e) => onDisasterChange?.(e.target.value)}>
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

      {error && <p className="insights-error" role="alert">{error}</p>}
      {(loading || (!ready && !error)) && (
        <p className="insights-state" role="status">
          <span className="insights-spinner" aria-hidden="true" />
          Loading {TABS.find(([key]) => key === tab)?.[1].toLowerCase()}…
        </p>
      )}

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
      {ready && tab === "forecast" && (
        <ForecastView
          data={data}
          canManageTransfers={canManageTransfers}
          onRefresh={load}
        />
      )}
      {ready && tab === "model" && (
        <section className="insights-analysis-section" aria-labelledby="risk-model-title">
          <div className="insights-section-heading">
            <div>
              <span className="insights-eyebrow">Machine-learning predictions</span>
              <h4 id="risk-model-title">AI risk model</h4>
              <p>Model predictions are separate from recorded observations and baseline resource demand.</p>
            </div>
          </div>
          <RiskModelPanel data={data} disasterId={disasterId} />
        </section>
      )}
      </ViewBoundary>
    </SectionCard>
  );
}


// ------------------------------------------------------------------ shelters

function ShelterView({ data }) {
  const rows = data.data || [];
  const areas = [...new Map(
    rows.map((row) => [String(row.area_id), row])
  ).values()];
  const sumComplete = (field) => (
    areas.some((row) => row[field] === null || row[field] === undefined)
      ? null
      : areas.reduce((total, row) => total + Number(row[field] || 0), 0)
  );
  const totals = areas.reduce(
    (t, r) => ({
      flagged: t.flagged + (
        ["shortage", "no_shelter", "no_operational_shelter", "incomplete_data"]
          .includes(r.status) ? 1 : 0
      )
    }),
    { flagged: 0 }
  );
  totals.capacity = sumComplete("capacity");
  totals.occupied = sumComplete("occupied");
  totals.available = sumComplete("available");
  const occupancy = (
    totals.capacity > 0 && totals.occupied !== null
      ? Math.min(100, (totals.occupied / totals.capacity) * 100)
      : null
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
      render: (r) => (
        r.occupancy_pct === null
          ? <span className="insights-data-gap">Not available</span>
          : <OccupancyBar value={r.occupancy_pct} />
      ) },
    { key: "status", label: "Status",
      render: (r) => <StatusBadge status={SHELTER_LABELS[r.status] || r.status} /> },
    { key: "shelter_warnings", label: "Data quality",
      render: (r) => r.shelter_warnings?.length
        ? <ul className="insights-warning-list">
          {r.shelter_warnings.map((warning) => <li key={warning}>{warning}</li>)}
        </ul>
        : <span className="insights-data-ok">Verified records</span> }
  ];

  return (
    <>
      {(data.warnings || []).map((warning) => (
        <p className="insights-inline-warning" key={warning}>{warning}</p>
      ))}
      <StatGrid>
        <StatCard label="Total capacity" value={fmt(totals.capacity)} />
        <StatCard label="Occupied" value={fmt(totals.occupied)} />
        <StatCard label="Available" value={fmt(totals.available)} />
        <StatCard label="Areas needing attention" value={totals.flagged}
          note={`Includes shortages, non-operational shelters, and incomplete data.`} />
      </StatGrid>
      <div className="insights-section-heading">
        <div>
          <h4>Shelter capacity and occupancy</h4>
          <p>Counts include verified sites linked to the selected disaster’s affected areas.</p>
        </div>
      </div>
      <div className="insights-capacity-panel">
        <div className="insights-capacity-heading">
          <div>
            <strong>Verified shelter occupancy</strong>
            <span>Temporarily closed sites are excluded from usable capacity and occupancy.</span>
          </div>
          <strong>{occupancy === null ? "Not available" : `${occupancy.toFixed(1)}%`}</strong>
        </div>
        <div
          className="insights-capacity-track"
          role="meter"
          aria-label="Verified shelter occupancy"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={occupancy === null ? undefined : Math.round(occupancy)}
        >
          <span
            className={occupancy !== null && occupancy >= data.thresholds.shortage_pct
              ? "is-critical" : ""}
            style={{ width: `${occupancy || 0}%` }}
          />
        </div>
      </div>
      <DataTable columns={columns} data={rows}
        rowKey="key"
        emptyMessage="No affected areas are linked to the selected disaster." />
      <p className="insights-muted">{data.note}</p>
    </>
  );
}


// ----------------------------------------------------------------- inventory

function InventoryView({ data }) {
  const items = data.items || [];
  const low = items.filter((item) => item.stock_status === "low").length;
  const unavailable = items.filter((item) => item.stock_status === "unavailable").length;
  const healthy = items.filter((item) => item.stock_status === "ok").length;
  const stockCount = items.length;
  const areaCols = [
    { key: "area_name", label: "Affected area",
      render: (r) => `${r.area_name}${r.district ? `, ${r.district}` : ""}` },
    { key: "items", label: "Items" },
    { key: "available_units", label: "Units available", render: (r) => fmt(r.available_units) },
    { key: "allocated_open_units", label: "Units allocated (open)", render: (r) => fmt(r.allocated_open_units) },
    { key: "low_stock", label: "Below minimum stock" },
    { key: "unavailable", label: "Out of stock" }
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

  const flagged = items.filter((i) => i.stock_status !== "ok");

  return (
    <>
      <div className="insights-section-heading">
        <div>
          <h4>Inventory availability</h4>
          <p>
            Scope: stock records in the selected disaster's affected areas and
            their sites. "Below minimum stock" compares each record with its own
            minimum level. It is a different check from "Short of estimated
            demand" on the Resource demand tab.
          </p>
        </div>
      </div>
      <StatGrid>
        <StatCard label="Inventory records" value={fmt(items.length)}
          note="Different units are not added together." />
        <StatCard label="Available / above minimum" value={fmt(healthy)} />
        <StatCard label="Below minimum stock" value={fmt(low)}
          note="Stock is at or below the minimum level set for that item." />
        <StatCard label="Out of stock" value={fmt(unavailable)} />
      </StatGrid>
      <div className="insights-stock-coverage">
        <div className="insights-capacity-heading">
          <div>
            <strong>Inventory record health</strong>
            <span>Counts by stock status; unlike units are not combined.</span>
          </div>
          <strong>{stockCount ? `${Math.round((healthy / stockCount) * 100)}% healthy` : "No records"}</strong>
        </div>
        <div className="insights-stock-track" aria-hidden="true">
          {stockCount > 0 && (
            <>
              <span className="stock-healthy" style={{ width: `${(healthy / stockCount) * 100}%` }} />
              <span className="stock-low" style={{ width: `${(low / stockCount) * 100}%` }} />
              <span className="stock-empty" style={{ width: `${(unavailable / stockCount) * 100}%` }} />
            </>
          )}
        </div>
        <div className="insights-stock-legend">
          <span><i className="stock-healthy" /> OK {fmt(healthy)}</span>
          <span><i className="stock-low" /> Below minimum {fmt(low)}</span>
          <span><i className="stock-empty" /> Out of stock {fmt(unavailable)}</span>
        </div>
      </div>
      <h4 className="insights-sub">By affected area</h4>
      <DataTable columns={areaCols} data={data.areas} rowKey="area_id"
        emptyMessage="No affected areas are linked to the selected disaster." />
      <h4 className="insights-sub">Items below minimum stock or out of stock</h4>
      <DataTable columns={itemCols} data={flagged} rowKey="resource_id"
        emptyMessage="No items are below minimum stock or out of stock." />
      <h4 className="insights-sub">All items</h4>
      <DataTable columns={itemCols} data={items} rowKey="resource_id"
        emptyMessage="No inventory recorded for these areas." />
      <p className="insights-muted">{data.note}</p>
    </>
  );
}


// ----------------------------------------------------------------------- map

const MAP_LEGEND = {
  observed: [
    ["ok", "OK"], ["watch", "Watch"], ["shortage", "Shortage"],
    ["incomplete_data", "Incomplete data"],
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
          ? `${risk} risk (${PROVENANCE_TEXT[p.predicted.prediction_type] || PROVENANCE_TEXT.unverified})`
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
      {(data.warnings || []).map((warning) => (
        <p className="insights-inline-warning" key={warning}>{warning}</p>
      ))}
      <div className="insights-section-heading">
        <div>
          <span className="insights-eyebrow">Observed and predicted layers</span>
          <h4>Risk and geographical map</h4>
          <p>Recorded conditions and stored predictions are shown separately; predictions are not confirmed outcomes.</p>
        </div>
      </div>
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
            <li>Shelter occupancy: {o.shelter_occupancy_pct === null
              ? o.shelter_status === "incomplete_data"
                ? "incomplete shelter data"
                : "no operational shelter data"
              : `${o.shelter_occupied}/${o.shelter_capacity} (${o.shelter_occupancy_pct}%)`}</li>
            {(o.shelter_warnings || []).map((warning) => (
            <li className="insights-inline-warning" key={warning}>{warning}</li>
            ))}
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
              <li>Source: {PROVENANCE_TEXT[pr.prediction_type] || PROVENANCE_TEXT.unverified}{pr.model_version ? ` (${pr.model_version})` : ""}</li>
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


function OccupancyBar({ value }) {
  const bounded = Math.min(100, Math.max(0, Number(value) || 0));
  const level = bounded >= 90 ? "is-critical" : bounded >= 75 ? "is-watch" : "";
  return (
    <span className="insights-inline-occupancy">
      <span className="insights-inline-track" aria-hidden="true">
        <span className={level} style={{ width: `${bounded}%` }} />
      </span>
      <span>{Number(value).toFixed(1)}%</span>
    </span>
  );
}


function DemandResourceCard({ item, quantity }) {
  const hasDemand = item.required !== null && item.required !== undefined;
  const hasAvailability = (
    item.effective_available !== null && item.effective_available !== undefined
  );
  const fill = hasDemand && hasAvailability && Number(item.required) > 0
    ? Math.min(100, Math.max(
      0, (Number(item.effective_available) / Number(item.required)) * 100
    ))
    : null;
  const label = FORECAST_LABELS[item.status] || item.status;

  return (
    <article className={`insights-resource-card status-${item.status}`}>
      <header className="insights-resource-card-head">
        <div>
          <h6>{item.label}</h6>
          <p>{item.rule}</p>
        </div>
        <StatusBadge status={label} />
      </header>
      <div className="insights-resource-primary">
        <div>
          <span>Estimated demand</span>
          <strong>{quantity(item.required, item.unit)}</strong>
        </div>
        <div>
          <span>Available incl. incoming</span>
          <strong>{quantity(item.effective_available, item.unit)}</strong>
        </div>
      </div>
      {fill !== null ? (
        <div className="insights-demand-progress">
          <div className="insights-demand-progress-label">
            <span>Demand coverage</span>
            <strong>{fill.toFixed(0)}%</strong>
          </div>
          <div
            className="insights-demand-track"
            role="meter"
            aria-label={`${item.label} demand coverage`}
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={Math.round(fill)}
          >
            <span
              className={fill < 100 ? "is-short" : "is-covered"}
              style={{ width: `${fill}%` }}
            />
          </div>
        </div>
      ) : (
        <p className="insights-data-gap">
          {hasDemand && Number(item.required) === 0
            ? "No positive demand is recorded for this resource."
            : "Coverage cannot be calculated from the available data."}
        </p>
      )}
      <dl className="insights-resource-facts">
        <div><dt>On-hand stock</dt><dd>{quantity(item.available, item.unit)}</dd></div>
        <div><dt>Pending commitments</dt><dd>{quantity(item.pending_commitments, item.unit)}</dd></div>
        <div><dt>Active reservations</dt><dd>{quantity(item.active_commitments, item.unit)}</dd></div>
        <div><dt>Incoming transfers</dt><dd>{quantity(item.incoming_commitments, item.unit)}</dd></div>
        <div><dt>Stock kept for emergencies</dt><dd>{quantity(item.minimum_stock, item.unit)}</dd></div>
        <div><dt>Shortage</dt><dd>{quantity(item.shortfall, item.unit)}</dd></div>
        <div><dt>Extra stock available to share</dt><dd>{quantity(item.transferable_surplus, item.unit)}</dd></div>
      </dl>
      {item.status === "inventory_missing" && (
        <p className="insights-inline-warning">No matching inventory record was found in this area.</p>
      )}
      {item.status === "unit_mismatch" && (
        <p className="insights-inline-warning">
          Inventory units ({item.inventory_unit || "unavailable"}) do not match the planning norm.
        </p>
      )}
      {item.status === "ambiguous_inventory" && (
        <p className="insights-inline-warning">
          Inventory matches multiple planning categories; this quantity is not estimated.
        </p>
      )}
    </article>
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

const COMPARABLE_ITEM_STATUSES = new Set([
  "shortage", "sufficient", "potential_surplus"
]);

const ITEM_STATUS_MESSAGES = {
  no_population_data: "Population data unavailable",
  incomplete_shelter_data: "Shelter population data incomplete",
  inventory_missing: "Inventory not recorded",
  unit_mismatch: "Inventory unit mismatch",
  ambiguous_inventory: "Inventory mapping is ambiguous",
  select_disaster: "Select one disaster to compare stock"
};

function hasFiniteNumber(value) {
  return typeof value === "number" && Number.isFinite(value);
}

function getForecastResources(rows) {
  const resources = new Map();
  rows.forEach((row) => {
    (row.items || []).forEach((item) => {
      if (item?.key && !resources.has(item.key)) {
        resources.set(item.key, item);
      }
    });
  });
  return [...resources.values()];
}

function ForecastItemState({ item }) {
  if (!item) return "No comparison data returned";
  return ITEM_STATUS_MESSAGES[item.status]
    || FORECAST_LABELS[item.status]
    || item.status
    || "Comparison unavailable";
}

function ResourceRequirementChart({ rows, singleDisaster, quantity }) {
  const resources = getForecastResources(rows);

  return (
    <section
      className="insights-demand-chart insights-demand-chart--wide"
      aria-labelledby="resource-requirement-chart-title"
    >
      <header className="insights-demand-chart-heading">
        <div>
          <h5 id="resource-requirement-chart-title">
            Requirement versus effective stock
          </h5>
          <p>
            Bars use a shared scale only within each resource. Effective stock
            includes active reservations and incoming transfers as returned by
            the forecast API.
          </p>
        </div>
        <div className="insights-chart-legend" aria-label="Chart legend">
          <span><i className="chart-required" /> Requirement</span>
          <span><i className="chart-effective" /> Effective stock</span>
        </div>
      </header>
      {resources.length === 0 ? (
        <p className="insights-data-gap">No resource requirements were returned.</p>
      ) : (
        <div className="insights-resource-chart-grid">
          {resources.map((resource) => {
            const entries = rows.map((row) => ({
              row,
              item: (row.items || []).find((candidate) => (
                candidate.key === resource.key
              ))
            }));
            const measuredValues = entries.flatMap(({ item }) => [
              hasFiniteNumber(item?.required) ? item.required : null,
              hasFiniteNumber(item?.effective_available)
                ? item.effective_available : null
            ]).filter((value) => value !== null);
            const maximum = measuredValues.length
              ? Math.max(...measuredValues) : null;

            const barWidth = (value) => (
              maximum !== null && maximum > 0
                ? `${Math.min(100, Math.max(0, value / maximum * 100))}%`
                : "0%"
            );

            return (
              <article className="insights-resource-chart" key={resource.key}>
                <h6>{resource.label}</h6>
                <ol>
                  {entries.map(({ row, item }) => {
                    const areaLabel = `${row.area_name} · #${row.disaster_id}`;
                    const unit = item?.unit || resource.unit || "";
                    return (
                      <li key={`${row.disaster_id}-${row.area_id}`}>
                        <strong className="insights-chart-area">{areaLabel}</strong>
                        <div className="insights-chart-measures">
                          <div>
                            <span>Requirement</span>
                            {hasFiniteNumber(item?.required) ? (
                              <>
                                <div className="insights-chart-track" aria-hidden="true">
                                  <span
                                    className="chart-required"
                                    style={{ width: barWidth(item.required) }}
                                  />
                                </div>
                                <strong>{quantity(item.required, unit)}</strong>
                              </>
                            ) : (
                              <em className="insights-data-gap">
                                Requirement unavailable
                              </em>
                            )}
                          </div>
                          <div>
                            <span>Effective stock</span>
                            {hasFiniteNumber(item?.effective_available) ? (
                              <>
                                <div className="insights-chart-track" aria-hidden="true">
                                  <span
                                    className="chart-effective"
                                    style={{ width: barWidth(item.effective_available) }}
                                  />
                                </div>
                                <strong>{quantity(item.effective_available, unit)}</strong>
                              </>
                            ) : (
                              <em className="insights-data-gap">
                                {singleDisaster
                                  ? <ForecastItemState item={item} />
                                  : "Stock comparison unavailable until one disaster is selected"}
                              </em>
                            )}
                          </div>
                        </div>
                      </li>
                    );
                  })}
                </ol>
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}

function InventoryCoverageChart({ rows, singleDisaster, quantity, unavailableNotice }) {
  const resources = getForecastResources(rows);

  return (
    <section
      className="insights-demand-chart"
      aria-labelledby="inventory-coverage-chart-title"
    >
      <header className="insights-demand-chart-heading">
        <div>
          <h5 id="inventory-coverage-chart-title">Inventory coverage</h5>
          <p>Coverage compares effective stock with the estimated requirement.</p>
        </div>
      </header>
      {!singleDisaster ? (
        <p className="insights-view-notice" role="note">{unavailableNotice}</p>
      ) : resources.length === 0 ? (
        <p className="insights-data-gap">No resource comparisons were returned.</p>
      ) : (
        <div className="insights-coverage-chart-list">
          {resources.map((resource) => (
            <section className="insights-coverage-resource" key={resource.key}>
              <h6>{resource.label}</h6>
              {(rows || []).map((row) => {
                const item = (row.items || []).find(
                  (candidate) => candidate.key === resource.key
                );
                const hasRequirement = hasFiniteNumber(item?.required);
                const hasStock = hasFiniteNumber(item?.effective_available);
                const canCompare = COMPARABLE_ITEM_STATUSES.has(item?.status);
                const coverage = (
                  canCompare && hasRequirement && item.required > 0 && hasStock
                ) ? item.effective_available / item.required * 100 : null;
                const coverageText = coverage === null
                  ? !canCompare
                    ? <ForecastItemState item={item} />
                    : !hasRequirement
                      ? "Requirement unavailable"
                      : item.required === 0
                        ? "No positive requirement; coverage is not applicable"
                        : "Effective stock unavailable"
                  : `${coverage.toFixed(0)}%`;
                const safeWidth = coverage === null
                  ? "0%"
                  : `${Math.min(100, Math.max(0, coverage))}%`;

                return (
                  <div
                    className="insights-coverage-chart-row"
                    key={`${row.disaster_id}-${row.area_id}`}
                  >
                    <span>{row.area_name} · #{row.disaster_id}</span>
                    {coverage === null ? (
                      <em className="insights-data-gap">{coverageText}</em>
                    ) : (
                      <div className="insights-coverage-chart-measure">
                        <div
                          className="insights-chart-track"
                          role="img"
                          aria-label={`${resource.label} coverage in ${row.area_name}: ${coverage.toFixed(0)} percent; ${quantity(item.effective_available, item.unit)} effective stock against ${quantity(item.required, item.unit)} required`}
                        >
                          <span
                            className={coverage < 100
                              ? "chart-coverage-short" : "chart-coverage-met"}
                            style={{ width: safeWidth }}
                          />
                        </div>
                        <strong>{coverageText}</strong>
                      </div>
                    )}
                  </div>
                );
              })}
            </section>
          ))}
        </div>
      )}
    </section>
  );
}

function ShelterOccupancyChart({ rows, quantity }) {
  return (
    <section
      className="insights-demand-chart"
      aria-labelledby="shelter-occupancy-chart-title"
    >
      <header className="insights-demand-chart-heading">
        <div>
          <h5 id="shelter-occupancy-chart-title">Shelter occupancy</h5>
          <p>Occupancy bars use the API-reported percentage; unavailable values stay unavailable.</p>
        </div>
      </header>
      <div className="insights-shelter-chart-list">
        {rows.map((row) => (
          <section
            className="insights-shelter-chart-area"
            key={`${row.disaster_id}-${row.area_id}`}
          >
            <h6>{row.area_name} · #{row.disaster_id}</h6>
            {(row.shelters || []).length === 0 ? (
              <p className="insights-data-gap">No shelter records returned for this area.</p>
            ) : (
              <ul>
                {row.shelters.map((shelter) => {
                  const hasOccupancy = hasFiniteNumber(shelter.occupancy_pct);
                  const width = hasOccupancy
                    ? `${Math.min(100, Math.max(0, shelter.occupancy_pct))}%`
                    : "0%";
                  return (
                    <li key={shelter.shelter_id}>
                      <div className="insights-shelter-chart-label">
                        <strong>{shelter.shelter_name}</strong>
                        <span>
                          {hasOccupancy
                            ? `${fmt(shelter.occupancy_pct)}%`
                            : "Occupancy unavailable"}
                        </span>
                      </div>
                      {hasOccupancy ? (
                        <div
                          className="insights-chart-track"
                          role="img"
                          aria-label={`${shelter.shelter_name}: ${fmt(shelter.occupancy_pct)} percent occupancy; ${quantity(shelter.occupied_population, "people")} of ${quantity(shelter.capacity, "people")} capacity`}
                        >
                          <span
                            className="chart-shelter-occupancy"
                            style={{ width }}
                          />
                        </div>
                      ) : (
                        <p className="insights-data-gap">
                          A valid occupancy percentage was not returned.
                        </p>
                      )}
                      <small>
                        {quantity(shelter.occupied_population, "people")} occupied
                        {" · "}
                        {quantity(shelter.capacity, "people")} capacity
                        {shelter.excluded_from_current_demand
                          ? " · Excluded from current demand" : ""}
                      </small>
                    </li>
                  );
                })}
              </ul>
            )}
          </section>
        ))}
      </div>
    </section>
  );
}

function AreaShortageSummary({ rows, singleDisaster, quantity, unavailableNotice }) {
  if (!singleDisaster) {
    return (
      <section className="insights-shortage-summary" aria-labelledby="area-shortage-title">
        <h5 id="area-shortage-title">Shortage summary by affected area</h5>
        <p className="insights-view-notice" role="note">{unavailableNotice}</p>
      </section>
    );
  }

  return (
    <section className="insights-shortage-summary" aria-labelledby="area-shortage-title">
      <div className="insights-demand-chart-heading">
        <div>
          <h5 id="area-shortage-title">Shortage summary by affected area</h5>
          <p>Shortages are listed per resource; quantities with different units are not added.</p>
        </div>
      </div>
      {rows.length === 0 ? (
        <p className="insights-data-gap">No affected-area comparisons were returned.</p>
      ) : (
        <div className="insights-shortage-area-grid">
          {rows.map((row) => {
            const items = row.items || [];
            const shortages = items.filter((item) => item.status === "shortage");
            const gaps = items.filter(
              (item) => !COMPARABLE_ITEM_STATUSES.has(item.status)
            );
            return (
              <article
                className="insights-shortage-area"
                key={`${row.disaster_id}-${row.area_id}`}
              >
                <h6>{row.area_name} · #{row.disaster_id}</h6>
                <strong>
                  {shortages.length} resource {shortages.length === 1 ? "shortage" : "shortages"}
                </strong>
                {shortages.length > 0 ? (
                  <ul>
                    {shortages.map((item) => (
                      <li key={item.key}>
                        <span>{item.label}</span>
                        <b>
                          {hasFiniteNumber(item.shortfall)
                            ? quantity(item.shortfall, item.unit)
                            : "Shortage amount unavailable"}
                        </b>
                      </li>
                    ))}
                  </ul>
                ) : (
                  <p>
                    {items.length === 0
                      ? "No resource comparison records were returned."
                      : "No shortages among resources with comparable population and stock data."}
                  </p>
                )}
                {gaps.length > 0 && (
                  <p className="insights-data-gap">
                    {gaps.length} resource comparison{gaps.length === 1 ? "" : "s"} need
                    {" "}attention; see the matrix and area details.
                  </p>
                )}
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}

function shortageMatrixValue(item, quantity) {
  if (!item) return { text: "No comparison returned", status: "unavailable" };
  if (item.status === "shortage") {
    return {
      text: hasFiniteNumber(item.shortfall)
        ? `Short ${quantity(item.shortfall, item.unit)}`
        : "Shortage amount unavailable",
      status: "shortage"
    };
  }
  if (item.status === "sufficient") {
    return { text: "No shortage reported", status: "covered" };
  }
  if (item.status === "potential_surplus") {
    return {
      text: hasFiniteNumber(item.transferable_surplus)
        ? `Covered · ${quantity(item.transferable_surplus, item.unit)} surplus`
        : "Covered; surplus amount unavailable",
      status: "covered"
    };
  }
  return {
    text: ITEM_STATUS_MESSAGES[item.status]
      || FORECAST_LABELS[item.status]
      || item.status
      || "Comparison unavailable",
    status: "unavailable"
  };
}

function ShortageMatrix({ rows, singleDisaster, quantity, unavailableNotice }) {
  const resources = getForecastResources(rows);

  return (
    <section className="insights-shortage-matrix" aria-labelledby="shortage-matrix-title">
      <div className="insights-demand-chart-heading">
        <div>
          <h5 id="shortage-matrix-title">Area-by-resource shortage matrix</h5>
          <p>Each cell preserves the resource unit and reports unavailable comparisons explicitly.</p>
        </div>
      </div>
      {!singleDisaster ? (
        <p className="insights-view-notice" role="note">{unavailableNotice}</p>
      ) : rows.length === 0 || resources.length === 0 ? (
        <p className="insights-data-gap">No area/resource comparisons were returned.</p>
      ) : (
        <div className="insights-matrix-scroll" tabIndex="0" role="region" aria-label="Scrollable area-by-resource shortage matrix">
          <table>
            <caption>
              Resource shortage or comparison status for each affected area.
            </caption>
            <thead>
              <tr>
                <th scope="col">Affected area</th>
                {resources.map((resource) => (
                  <th scope="col" key={resource.key}>
                    {resource.label}
                    {resource.unit ? ` (${resource.unit})` : ""}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={`${row.disaster_id}-${row.area_id}`}>
                  <th scope="row">{row.area_name} · #{row.disaster_id}</th>
                  {resources.map((resource) => {
                    const item = (row.items || []).find(
                      (candidate) => candidate.key === resource.key
                    );
                    const result = shortageMatrixValue(item, quantity);
                    return (
                      <td key={resource.key}>
                        <span className={`insights-matrix-status is-${result.status}`}>
                          {result.text}
                        </span>
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function ForecastView({ data, canManageTransfers, onRefresh }) {
  const [selectedResources, setSelectedResources] = useState({});
  const [quantities, setQuantities] = useState({});
  const [dismissed, setDismissed] = useState({});
  const [actionId, setActionId] = useState(null);
  const [actionMessage, setActionMessage] = useState("");
  const [actionError, setActionError] = useState("");
  const rows = data.data || [];
  const quantity = (value, unit) =>
    value === null || value === undefined ? "—" : `${fmt(value)} ${unit || ""}`.trim();
  const parameters = data.method.parameters;
  const singleDisaster = Boolean(data.method.inventory_comparison_enabled);
  const recommendations = data.recommendations || [];
  const visibleRecommendations = recommendations.filter(
    (item) => !dismissed[item.recommendation_id]
  );
  const estimatesComplete = rows.every(
    (row) => row.area_demand_population !== null
      && row.area_demand_population !== undefined
  );
  const populationTotal = singleDisaster && estimatesComplete
    ? rows.reduce((total, row) => total + Number(row.area_demand_population), 0)
    : null;
  const shelterTotal = singleDisaster
    ? rows.reduce((total, row) => total + Number(row.shelter_count || 0), 0)
    : null;
  const shortageAreas = singleDisaster
    ? rows.filter((row) => row.shortage_items > 0).length
    : null;
  const warningCount = rows.reduce(
    (total, row) => total + (row.shelter_warnings || []).length, 0
  );
  const resourceGapCount = singleDisaster
    ? rows.reduce(
      (total, row) => total + (row.items || []).filter(
        (item) => !COMPARABLE_ITEM_STATUSES.has(item.status)
      ).length,
      0
    )
    : null;
  const coverageInfo = data.population_coverage || {
    areas_total: rows.length,
    areas_with_population: rows.filter(
      (row) => row.area_demand_population !== null
        && row.area_demand_population !== undefined
    ).length,
    areas_without_population: [],
    comparisons_unavailable: 0
  };
  const populationCoverage = coverageInfo.areas_with_population;
  const missingAreas = coverageInfo.areas_without_population || [];
  const recommendationStatusLabels = {
    recommended: "Matches found",
    insufficient_data: "Data gaps",
    none: "No suitable area found to share resources",
    select_disaster: "Select one disaster"
  };

  const reviewRecommendation = async (recommendation, action) => {
    setActionId(recommendation.recommendation_id);
    setActionError("");
    setActionMessage("");
    if (action === "reject") {
      setDismissed((previous) => ({
        ...previous,
        [recommendation.recommendation_id]: true
      }));
      setActionMessage("Recommendation dismissed for this view; no allocation was created.");
      setActionId(null);
      return;
    }

    const options = recommendation.source_resource_options || [];
    const resourceId = selectedResources[recommendation.recommendation_id]
      || options[0]?.resource_id;
    const selectedOption = options.find(
      (option) => String(option.resource_id) === String(resourceId)
    );
    const maxQuantity = Math.min(
      Number(recommendation.available_transferable_surplus),
      Number(recommendation.recipient_shortage),
      Number(selectedOption?.max_transferable || 0)
    );
    const transferQuantity = Number(
      quantities[recommendation.recommendation_id]
      ?? Math.min(Number(recommendation.suggested_quantity), maxQuantity)
    );

    if (!selectedOption || !Number.isFinite(transferQuantity)
      || transferQuantity <= 0 || transferQuantity > maxQuantity) {
      setActionError("Select a compatible source stock record and a quantity within the current safe maximum.");
      setActionId(null);
      return;
    }

    try {
      const result = await apiRequest("/allocations/from-recommendation", {
        method: "POST",
        body: JSON.stringify({
          resource_id: Number(resourceId),
          disaster_id: Number(recommendation.disaster_id),
          source_area_id: Number(recommendation.source_area_id),
          destination_area_id: Number(recommendation.destination_area_id),
          area_id: Number(recommendation.source_area_id),
          destination_location_id: Number(recommendation.destination_area_id),
          resource_key: recommendation.resource_key,
          quantity_allocated: transferQuantity,
          days: parameters.days,
          household_size: parameters.household_size,
          coverage_pct: parameters.coverage_pct
        })
      });
      setActionMessage(
        result.message || "Transfer submitted for coordinator approval."
      );
      setQuantities((previous) => {
        const next = { ...previous };
        delete next[recommendation.recommendation_id];
        return next;
      });
      await onRefresh();
    } catch (error) {
      setActionError(error.message || "Unable to submit this transfer.");
    } finally {
      setActionId(null);
    }
  };

  return (
    <>
      <section className="insights-analysis-section" aria-labelledby="demand-title">
        <div className="insights-section-heading">
          <div>
            <span className="insights-eyebrow">Calculated estimate · not ML prediction</span>
            <h4 id="demand-title">Calculated Planning Estimate · Rule-Based</h4>
            <p>
              {data.method.notice} Machine-learning predictions are not used in
              these multi-resource calculations.
            </p>
          </div>
          <StatusBadge status="Calculated · not ML" />
        </div>
        <div className="insights-assumption-strip">
          <span><strong>{parameters.days}</strong> day planning period</span>
          <span><strong>{parameters.household_size}</strong> people per household</span>
          <span><strong>{parameters.coverage_pct}%</strong> population coverage</span>
          <span>Planning norms are estimates, not confirmed requests.</span>
        </div>
      </section>

      <StatGrid>
        <StatCard label={singleDisaster ? "Affected areas" : "Area-disaster records"}
          value={fmt(rows.length)}
          note={singleDisaster ? "Linked to the selected disaster." : "Areas may recur across disasters."} />
        <StatCard label="People needing support"
          value={populationTotal === null ? "Incomplete" : fmt(populationTotal)}
          note={singleDisaster
            ? `${populationCoverage} of ${rows.length} areas have a usable estimate.`
            : "Select one disaster to avoid cross-disaster double-counting."} />
        <StatCard label="Verified shelters"
          value={shelterTotal === null ? "Select one" : fmt(shelterTotal)}
          note="Uses affected-area and direct shelter-site links." />
        <StatCard label={singleDisaster ? "Areas short of estimated demand" : "Stock comparison"}
          value={shortageAreas === null ? "Select one" : fmt(shortageAreas)}
          note={singleDisaster
            ? `Stock after reservations is less than the estimated need for ${parameters.days} days.`
            : "Disabled for All open disasters."} />
      </StatGrid>

      <section className="insights-coverage" aria-label="Data coverage">
        <div>
          <span className="insights-eyebrow">Areas with enough information</span>
          <strong>{populationCoverage} of {rows.length} areas have population information</strong>
          <p>
            Demand uses people staying in open shelters; if that is missing, a
            usable impact report is used.
            {missingAreas.length > 0 && singleDisaster && (
              <>
                {" "}{fmt(coverageInfo.comparisons_unavailable)} resource
                comparison(s) cannot be made. They belong to{" "}
                {missingAreas.map((area) => `${area.area_name} (${fmt(area.comparisons_unavailable)})`).join(", ")}
                , not to separate areas.
              </>
            )}
          </p>
        </div>
        <div className={warningCount ? "insights-coverage-count has-warnings" : "insights-coverage-count"}>
          <strong>{fmt(warningCount)}</strong>
          <span>shelter data warnings</span>
        </div>
        {singleDisaster && (
          <div className={resourceGapCount ? "insights-coverage-count has-warnings" : "insights-coverage-count"}>
            <strong>{fmt(resourceGapCount)}</strong>
            <span>resource comparisons unavailable</span>
          </div>
        )}
      </section>

      {singleDisaster ? (
        <p className="insights-muted">
          Pending, approved, and dispatched transfers reserve source stock
          until verified delivery. Incoming area transfers reduce the
          destination shortage but are not treated as physical stock.
        </p>
      ) : (
        <p className="insights-view-notice" role="note">
          {data.method.inventory_comparison_notice}
        </p>
      )}
      {(data.warnings || []).map((warning) => (
        <p className="insights-inline-warning" key={warning}>{warning}</p>
      ))}

      {rows.length > 0 && (
        <>
          <AreaShortageSummary
            rows={rows}
            singleDisaster={singleDisaster}
            quantity={quantity}
            unavailableNotice={data.method.inventory_comparison_notice}
          />
          <div className="insights-demand-visuals">
            <ResourceRequirementChart
              rows={rows}
              singleDisaster={singleDisaster}
              quantity={quantity}
            />
            <InventoryCoverageChart
              rows={rows}
              singleDisaster={singleDisaster}
              quantity={quantity}
              unavailableNotice={data.method.inventory_comparison_notice}
            />
            <ShelterOccupancyChart rows={rows} quantity={quantity} />
          </div>
          <ShortageMatrix
            rows={rows}
            singleDisaster={singleDisaster}
            quantity={quantity}
            unavailableNotice={data.method.inventory_comparison_notice}
          />
        </>
      )}

      {rows.length === 0 && (
        <div className="insights-empty-state">
          <strong>No affected areas to analyze</strong>
          <p>No disaster-area links are available for this disaster or your assigned scope.</p>
        </div>
      )}

      {rows.map((row) => (
        <details className="insights-forecast-card" key={`${row.disaster_id}-${row.area_id}`}>
          <summary className="insights-forecast-head">
            <div>
              <h4>{row.area_name} · #{row.disaster_id} {row.disaster_type}</h4>
              <div className="insights-area-summary">
                <span>{row.area_demand_population === null || row.area_demand_population === undefined ? "Population information is missing" : `${fmt(row.area_demand_population)} people in estimate`}</span>
                <span>{fmt(row.shelter_count)} verified shelters</span>
                <span>{fmt(row.shortage_items)} resource shortages</span>
              </div>
            </div>
            {row.priority_rank ? (
              <StatusBadge status={`Priority ${row.priority_rank}`} />
            ) : (
              <StatusBadge status={!singleDisaster
                ? "Select one disaster"
                : ["available", "verified_zero"].includes(row.population_state)
                  ? "No shortage" : "Population information missing"} />
            )}
          </summary>
          <div className="insights-demand-context">
            <div>
              <span>Demand population</span>
              <strong>{row.area_demand_population === null || row.area_demand_population === undefined ? "Not available" : `${fmt(row.area_demand_population)} people`}</strong>
              <small>{fmt(row.area_demand_households)} households · {POPULATION_BASIS_TEXT[row.area_demand_basis] || row.area_demand_basis}</small>
            </div>
            <p>{row.area_demand_basis_detail}</p>
            <details className="insights-reference-details">
              <summary>Population reference and calculation basis</summary>
              <p>
                {fmt(row.people)} people / {fmt(row.households)} households ·{" "}
                {row.population_basis_detail}
              </p>
            </details>
          </div>
          {(row.shelter_warnings || []).map((warning) => (
            <p className="insights-inline-warning" key={warning}>{warning}</p>
          ))}
          <div className="insights-subsection-heading">
            <div>
              <h5>Resource demand and area inventory</h5>
              <p>Stock is held at the geographical-area level; it is not assigned to individual shelters.</p>
            </div>
            <span className="insights-subsection-tag">Area-level inventory</span>
          </div>
          <div className="insights-resource-grid">
            {row.items.map((item) => (
              <DemandResourceCard
                key={item.key}
                item={item}
                quantity={quantity}
              />
            ))}
          </div>
          <div className="insights-subsection-heading">
            <div>
              <h5>Shelter-wise demand basis</h5>
              <p>Verified sites contribute occupancy only when their current status and values support it.</p>
            </div>
          </div>
          {(row.shelters || []).length === 0 ? (
            <p className="insights-empty-state">No verified shelters are recorded under this affected area.</p>
          ) : (
            <div className="insights-shelter-grid">
              {row.shelters.map((shelter) => (
                <article className="insights-shelter-card" key={shelter.shelter_id}>
                  <header>
                    <h6>{shelter.shelter_name}</h6>
                    <StatusBadge status={shelter.status === "temporarily_closed"
                      ? "Temporarily closed" : shelter.status} />
                  </header>
                  <div className="insights-shelter-facts">
                    <span><strong>{fmt(shelter.occupied_population)}</strong> recorded occupants</span>
                    <span><strong>{fmt(shelter.capacity)}</strong> capacity</span>
                    <span><strong>{shelter.occupancy_pct === null
                      ? "Not available" : `${shelter.occupancy_pct}%`}</strong> occupancy</span>
                  </div>
                  {shelter.excluded_from_current_demand && (
                    <p className="insights-data-gap">
                      Temporarily closed; not included in operational occupancy or current demand.
                    </p>
                  )}
                  {shelter.demand_population === null && (
                    <p className="insights-inline-warning">
                      Demand cannot be calculated from this shelter until occupancy data is verified.
                    </p>
                  )}
                </article>
              ))}
            </div>
          )}
          {row.not_estimated.length > 0 && (
            <p className="insights-view-notice">
              Not estimated (no per-person norm): {row.not_estimated.map(
                (n) => `${n.resource_name} — ${fmt(n.available)} ${n.unit} in stock`).join("; ")}.
            </p>
          )}
        </details>
      ))}

      <section
        className={`insights-recommendations status-${data.recommendation_status || "none"}`}
        aria-labelledby="redistribution-title"
      >
        <div className="insights-section-heading">
          <div>
            <span className="insights-eyebrow">Advisory only</span>
            <h4 id="redistribution-title">Resource redistribution recommendations</h4>
          </div>
          <StatusBadge status={
            recommendationStatusLabels[data.recommendation_status]
            || data.recommendation_status
            || "No status"
          } />
        </div>
        <p className="insights-recommendation-message" role="status">
          {data.recommendation_message}
        </p>
        {data.recommendation_reasons?.length > 0 && (
          <ul className="insights-reason-list">
            {data.recommendation_reasons.map((reason) => <li key={reason}>{reason}</li>)}
          </ul>
        )}
        {data.recommendation_matching_order && (
          <details className="insights-reference-details">
            <summary>How matches are ordered</summary>
            <p>{data.recommendation_matching_order}</p>
          </details>
        )}
        <p className="insights-muted" role="note">
          A recommendation is not an allocation. Accepting submits a pending request for coordinator review.
          Approval, volunteer assignment, dispatch, and verified delivery remain separate steps; inventory
          is not moved when a suggestion is generated or accepted.
        </p>
        {actionMessage && <p className="insights-success" role="status">{actionMessage}</p>}
        {actionError && <p className="insights-error" role="alert">{actionError}</p>}
        {visibleRecommendations.length > 0 ? (
          <div className="insights-detail-grid">
            {visibleRecommendations.map((recommendation) => {
              const options = recommendation.source_resource_options || [];
              const selectedResourceId = selectedResources[recommendation.recommendation_id]
                || options[0]?.resource_id;
              const selectedOption = options.find(
                (option) => String(option.resource_id) === String(selectedResourceId)
              );
              const maxQuantity = Math.min(
                Number(recommendation.available_transferable_surplus),
                Number(recommendation.recipient_shortage),
                Number(selectedOption?.max_transferable || 0)
              );
              const transferQuantity = quantities[recommendation.recommendation_id]
                ?? Math.min(Number(recommendation.suggested_quantity), maxQuantity);
              const isBusy = actionId === recommendation.recommendation_id;
              return (
              <article
                className="insights-detail"
                key={recommendation.recommendation_id}
              >
                <div className="insights-forecast-head">
                  <h4>
                    {recommendation.resource_name}:{" "}
                    {quantity(recommendation.suggested_quantity, recommendation.unit)}
                  </h4>
                  <StatusBadge status="Recommended" />
                </div>
                <p className="insights-muted">
                  Disaster: {recommendation.disaster_type} (#
                  {recommendation.disaster_id})
                </p>
                <p>
                  <strong>Source:</strong> {recommendation.source_area_name}
                  {" · "}
                  <strong>Destination:</strong> {recommendation.destination_area_name}
                </p>
                <p>
                  <strong>Transferable surplus before suggestion:</strong>{" "}
                  {quantity(
                    recommendation.available_transferable_surplus,
                    recommendation.unit
                  )}
                  {" · "}
                  <strong>Recipient shortage:</strong>{" "}
                  {quantity(recommendation.recipient_shortage, recommendation.unit)}
                </p>
                <p>
                  <strong>Source surplus after suggestion:</strong>{" "}
                  {quantity(recommendation.source_remaining_surplus, recommendation.unit)}
                  {" · "}
                  <strong>Recipient shortage remaining:</strong>{" "}
                  {quantity(recommendation.remaining_shortage, recommendation.unit)}
                </p>
                <p><strong>Reason:</strong> {recommendation.reason}</p>
                {canManageTransfers && data.method.inventory_comparison_enabled && (
                  <div className="recommendation-actions">
                    {options.length > 0 ? (
                      <>
                        <label className="insights-field">
                          Source inventory record
                          <select
                            value={selectedResourceId || ""}
                            onChange={(event) => {
                              const nextOption = options.find(
                                (option) => String(option.resource_id) === event.target.value
                              );
                              setSelectedResources((previous) => ({
                                ...previous,
                                [recommendation.recommendation_id]: event.target.value
                              }));
                              setQuantities((previous) => ({
                                ...previous,
                                [recommendation.recommendation_id]: nextOption
                                  ? Math.min(
                                    Number(recommendation.suggested_quantity),
                                    Number(nextOption.max_transferable),
                                    Number(recommendation.recipient_shortage)
                                  )
                                  : ""
                              }));
                            }}
                            disabled={isBusy}
                          >
                            {options.map((option) => (
                              <option key={option.resource_id} value={option.resource_id}>
                                {option.resource_name} · #{option.resource_id} · max{" "}
                                {quantity(option.max_transferable, option.unit)}
                              </option>
                            ))}
                          </select>
                        </label>
                        <label className="insights-field">
                          Transfer quantity (maximum {quantity(maxQuantity, recommendation.unit)})
                          <input
                            type="number"
                            min="0.01"
                            max={maxQuantity}
                            step="0.01"
                            value={transferQuantity}
                            onChange={(event) => setQuantities((previous) => ({
                              ...previous,
                              [recommendation.recommendation_id]: event.target.value
                            }))}
                            disabled={isBusy}
                          />
                        </label>
                      </>
                    ) : (
                      <p className="insights-muted">
                        No compatible source stock record is available for coordinator review.
                      </p>
                    )}
                    <div className="recommendation-action-buttons">
                      <button
                        type="button"
                        disabled={isBusy || options.length === 0}
                        onClick={() => reviewRecommendation(recommendation, "accept")}
                      >
                        {isBusy ? "Submitting…" : "Accept for approval"}
                      </button>
                      <button
                        type="button"
                        className="recommendation-reject"
                        disabled={isBusy}
                        onClick={() => reviewRecommendation(recommendation, "reject")}
                      >
                        Reject suggestion
                      </button>
                    </div>
                    <p className="insights-muted">
                      Acceptance creates a pending allocation only. Inventory is not moved
                      until authorized delivery verification.
                    </p>
                  </div>
                )}
              </article>
              );
            })}
          </div>
        ) : (
          <div className="insights-empty-state">
            <strong>
              {recommendations.length > 0
                ? "All suggestions dismissed for this view"
                : data.recommendation_status === "insufficient_data"
                ? "No safe recommendation with the current data"
                : data.recommendation_status === "select_disaster"
                  ? "Select one disaster to compare stock"
                  : "No compatible donor and recipient match"}
            </strong>
            <p>
              {recommendations.length > 0
                ? "Dismissed suggestions are not saved and did not create allocations."
                : "No quantities are invented to fill this section. A match requires verified recipient shortage and transferable surplus for the same resource with compatible units."}
            </p>
          </div>
        )}
      </section>

      <details className="insights-norms">
        <summary>Planning assumptions and data sources</summary>
        <div className="insights-norm-grid">
          {data.method.norms.map((n) => (
            <div key={n.label}>
              <strong>{n.label}</strong>
              <span>{n.rule}</span>
              <em>{n.source}</em>
            </div>
          ))}
        </div>
        <p className="insights-muted">{data.method.not_estimated}</p>
      </details>
    </>
  );
}

export default AnalyticsInsights;
