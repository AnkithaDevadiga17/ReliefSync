import { useEffect, useState } from "react";

import {
  DataTable,
  PageHeader,
  SearchFilters,
  SectionCard,
  StatGrid,
  StatCard
} from "../../components/ModuleUI";

import { apiRequest } from "../../services/api";
import { useAuth } from "../../context/AuthContext";

import "../../styles/Modules.css";
import "./Locations.css";


// Two clearly separate kinds of location:
//   Geographical = affected areas (where the disaster happened)
//   Operational  = sites used to run the response (belong to one area)
const GEOGRAPHICAL_TYPES = [
  "Disaster Affected Area",
  "Village",
  "Town",
  "City",
  "Taluk",
  "Other"
];

const OPERATIONAL_TYPES = [
  "Volunteer Home Base",
  "Relief Camp Site",
  "Shelter",
  "Distribution Point",
  "Other Operational Site"
];

const emptyForm = {
  category: "geographical",
  location_name: "",
  location_type: "Disaster Affected Area",
  district: "",
  state: "Karnataka",
  country: "India",
  latitude: "",
  longitude: "",
  pincode: "",
  parent_location_id: "",
  disaster_ids: []
};


function disasterLabel(disaster) {
  return `#${disaster.disaster_id} ${disaster.disaster_type} - ` +
    `${disaster.location_name || "Unknown area"} ` +
    `(${disaster.severity}, ${disaster.status})`;
}


function CategoryBadge({ category }) {
  const operational = category === "operational";

  return (
    <span
      className={
        "loc-badge " + (operational ? "loc-badge-op" : "loc-badge-geo")
      }
    >
      {operational ? "Operational" : "Geographical"}
    </span>
  );
}


function Locations() {

  const { user } = useAuth();

  const role = user?.role?.toLowerCase();
  const isNgo = role === "ngo";

  // Coordinators and NGOs only ever receive their assigned disasters.
  const isScoped = ["coordinator", "ngo"].includes(role);

  const canManage =
    role === "admin" || role === "coordinator" || isNgo;


  const [locations, setLocations] = useState([]);
  const [disasters, setDisasters] = useState([]);

  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);

  const [showForm, setShowForm] = useState(false);
  const [editingId, setEditingId] = useState(null);

  const [formData, setFormData] = useState(emptyForm);

  const [search, setSearch] = useState("");
  const [typeFilter, setTypeFilter] = useState("All");

  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");


  // Disaster-first browser
  const [selectedDisasterId, setSelectedDisasterId] = useState("");
  const [areas, setAreas] = useState([]);
  const [selectedAreaId, setSelectedAreaId] = useState("");
  const [operational, setOperational] = useState([]);
  const [opTypeFilter, setOpTypeFilter] = useState("All");
  const [selectedOpId, setSelectedOpId] = useState("");
  const [browseLoading, setBrowseLoading] = useState(false);
  const [browseError, setBrowseError] = useState("");
  const [refreshKey, setRefreshKey] = useState(0);


  // ----------------------------------
  // LOAD LOCATIONS
  // ----------------------------------

  const loadLocations = async () => {

    try {

      setLoading(true);

      const response = await apiRequest("/locations");

      setLocations(response.data || []);

      setError("");

    } catch (err) {

      setError(err.message || "Unable to load locations.");

    } finally {

      setLoading(false);

    }
  };


  // ----------------------------------
  // LOAD DISASTERS (start of the workflow)
  // ----------------------------------

  const loadDisasters = async () => {

    try {

      const response = await apiRequest("/disasters");

      setDisasters(response.data || []);

    } catch (err) {

      setBrowseError(err.message || "Unable to load disasters.");

    }
  };


  useEffect(() => {
    loadLocations();
    loadDisasters();
  }, []);


  // ----------------------------------
  // STEP 2: affected areas of the selected disaster
  // ----------------------------------

  useEffect(() => {

    let cancelled = false;

    async function loadAreas() {

      if (!selectedDisasterId) {
        setAreas([]);
        return;
      }

      try {

        setBrowseLoading(true);
        setBrowseError("");

        const response = await apiRequest(
          `/locations?disaster_id=${selectedDisasterId}`
        );

        if (!cancelled) {
          setAreas(response.data || []);
        }

      } catch (err) {

        if (!cancelled) {
          setBrowseError(err.message || "Unable to load affected areas.");
        }

      } finally {

        if (!cancelled) {
          setBrowseLoading(false);
        }

      }
    }

    loadAreas();

    return () => {
      cancelled = true;
    };

  }, [selectedDisasterId, refreshKey]);


  // ----------------------------------
  // STEP 3: operational locations of the selected area
  // ----------------------------------

  useEffect(() => {

    let cancelled = false;

    async function loadOperational() {

      if (!selectedAreaId) {
        setOperational([]);
        return;
      }

      try {

        setBrowseLoading(true);
        setBrowseError("");

        const response = await apiRequest(
          `/locations?parent_id=${selectedAreaId}`
        );

        if (!cancelled) {
          setOperational(response.data || []);
        }

      } catch (err) {

        if (!cancelled) {
          setBrowseError(
            err.message || "Unable to load operational locations."
          );
        }

      } finally {

        if (!cancelled) {
          setBrowseLoading(false);
        }

      }
    }

    loadOperational();

    return () => {
      cancelled = true;
    };

  }, [selectedAreaId, refreshKey]);


  const handleDisasterSelect = (e) => {

    // Changing the disaster clears everything chosen below it, so
    // locations of different disasters can never be mixed.
    setSelectedDisasterId(e.target.value);
    setSelectedAreaId("");
    setSelectedOpId("");
    setOperational([]);
    setOpTypeFilter("All");
    setBrowseError("");

  };

  // One assigned disaster: open it straight away instead of asking the user to pick.
  useEffect(() => {
    if (isScoped && disasters.length === 1 && !selectedDisasterId) handleDisasterSelect({ target: { value: String(disasters[0].disaster_id) } });
  }, [isScoped, disasters, selectedDisasterId]);


  const handleAreaSelect = (areaId) => {

    setSelectedAreaId(String(areaId));
    setSelectedOpId("");
    setOpTypeFilter("All");

  };


  // ----------------------------------
  // HANDLE INPUT CHANGES
  // ----------------------------------

  const handleChange = (e) => {

    const { name, value } = e.target;

    if (name === "category") {

      // Switching category resets the type and the fields that only
      // apply to one category.
      setFormData(previous => ({
        ...previous,
        category: value,
        location_type:
          value === "operational"
            ? OPERATIONAL_TYPES[0]
            : GEOGRAPHICAL_TYPES[0],
        parent_location_id: "",
        disaster_ids: []
      }));

      return;
    }

    setFormData(previous => ({
      ...previous,
      [name]: value
    }));

  };


  const toggleDisaster = (disasterId) => {

    setFormData(previous => ({
      ...previous,
      disaster_ids: previous.disaster_ids.includes(disasterId)
        ? previous.disaster_ids.filter(id => id !== disasterId)
        : [...previous.disaster_ids, disasterId]
    }));

  };


  // ----------------------------------
  // OPEN ADD FORM
  // ----------------------------------

  const handleAdd = () => {

    setEditingId(null);

    setFormData({
      ...emptyForm,
      ...(isNgo
        ? {
            category: "operational",
            location_type: OPERATIONAL_TYPES[0],
            parent_location_id: selectedAreaId
          }
        : {}),
      disaster_ids: []
    });

    setError("");
    setNotice("");

    setShowForm(true);

  };


  // ----------------------------------
  // OPEN EDIT FORM
  // ----------------------------------

  const handleEdit = (location) => {

    setEditingId(location.location_id);

    const category =
      location.location_category === "operational"
        ? "operational"
        : "geographical";

    setFormData({
      category,
      location_name: location.location_name || "",
      location_type: location.location_type || "Other",
      district: location.district || "",
      state: location.state || "Karnataka",
      country: location.country || "India",
      latitude: location.latitude ?? "",
      longitude: location.longitude ?? "",
      pincode: location.pincode || "",
      parent_location_id: location.parent_location_id
        ? String(location.parent_location_id)
        : "",
      disaster_ids:
        category === "geographical"
          ? [...(location.disaster_ids || [])]
          : []
    });

    setError("");
    setNotice("");

    setShowForm(true);

    window.scrollTo({ top: 0, behavior: "smooth" });

  };


  // ----------------------------------
  // CLOSE FORM
  // ----------------------------------

  const closeForm = () => {

    setShowForm(false);

    setEditingId(null);

    setFormData({ ...emptyForm, disaster_ids: [] });

    setError("");

  };


  // ----------------------------------
  // ADD / UPDATE LOCATION
  // ----------------------------------

  const handleSubmit = async (e) => {

    e.preventDefault();

    setError("");
    setNotice("");

    if (
      (formData.latitude === "") !==
      (formData.longitude === "")
    ) {

      setError(
        "Please enter both latitude and longitude, or leave both empty."
      );

      return;
    }


    const latitude =
      formData.latitude === ""
        ? null
        : Number(formData.latitude);

    const longitude =
      formData.longitude === ""
        ? null
        : Number(formData.longitude);


    if (
      latitude !== null &&
      (!Number.isFinite(latitude) || latitude < -90 || latitude > 90)
    ) {

      setError("Latitude must be between -90 and 90.");

      return;
    }


    if (
      longitude !== null &&
      (!Number.isFinite(longitude) ||
        longitude < -180 ||
        longitude > 180)
    ) {

      setError("Longitude must be between -180 and 180.");

      return;
    }


    if (
      formData.category === "operational" &&
      !formData.parent_location_id
    ) {

      setError(
        "Select the affected area this operational location belongs to."
      );

      return;
    }


    const { category, parent_location_id, disaster_ids, ...fields } =
      formData;

    const payload = {
      ...fields,
      latitude,
      longitude,
      ...(category === "operational"
        ? { parent_location_id: Number(parent_location_id) }
        : { disaster_ids })
    };


    try {

      setSaving(true);

      const isEditing = editingId !== null;

      const response = await apiRequest(
        isEditing
          ? `/locations/${editingId}`
          : "/locations",
        {
          method: isEditing ? "PUT" : "POST",
          body: JSON.stringify(payload)
        }
      );


      setShowForm(false);

      setEditingId(null);

      setFormData({ ...emptyForm, disaster_ids: [] });

      setNotice(
        response.message ||
        (isEditing
          ? "Location updated successfully."
          : "Location added successfully.")
      );

      await loadLocations();

      // Refresh the disaster-first browser too.
      setRefreshKey(key => key + 1);

    } catch (err) {

      setError(err.message || "Unable to save location.");

    } finally {

      setSaving(false);

    }

  };


  // ----------------------------------
  // DELETE LOCATION
  // ----------------------------------

  const handleDelete = async (location) => {

    const confirmed = window.confirm(
      `Do you want to delete ${location.location_name}?\n\nLocations already used by other modules cannot be deleted.`
    );

    if (!confirmed) {
      return;
    }


    try {

      setError("");
      setNotice("");

      const response = await apiRequest(
        `/locations/${location.location_id}`,
        {
          method: "DELETE"
        }
      );

      setNotice(
        response.message || "Location deleted successfully."
      );

      if (String(location.location_id) === selectedAreaId) {
        setSelectedAreaId("");
      }

      if (String(location.location_id) === selectedOpId) {
        setSelectedOpId("");
      }

      await loadLocations();

      setRefreshKey(key => key + 1);

    } catch (err) {

      const linkedModules = err.data?.linked_modules;

      if (linkedModules?.length) {

        setError(
          `${err.message} Linked modules: ${linkedModules.join(", ")}.`
        );

      } else {

        setError(err.message || "Unable to delete location.");

      }

    }

  };


  // ----------------------------------
  // FILTER LOCATIONS (management list)
  // ----------------------------------

  const locationTypes = [
    ...new Set(
      locations
        .map(location => location.location_type)
        .filter(Boolean)
    )
  ];


  const filteredLocations = locations.filter(location => {

    const searchText = search.toLowerCase().trim();

    const searchableValues = [
      location.location_id,
      location.location_name,
      location.location_type,
      location.parent_location_name,
      location.district,
      location.state,
      location.country,
      location.pincode
    ];

    const matchesSearch = searchableValues.some(value =>
      String(value || "")
        .toLowerCase()
        .includes(searchText)
    );

    const matchesType =
      typeFilter === "All" ||
      location.location_type === typeFilter;

    return matchesSearch && matchesType;

  });


  // ----------------------------------
  // TABLE DATA
  // ----------------------------------

  const tableData = filteredLocations.map(location => ({

    locationId: location.location_id,

    id: `LOC-${String(location.location_id).padStart(3, "0")}`,

    name: location.location_name,

    type: location.location_type || "—",

    belongsTo: location.parent_location_name || "—",

    disasterText: (location.disaster_ids || []).length
      ? location.disaster_ids.map(id => `#${id}`).join(", ")
      : "—",

    district: location.district,

    state: location.state,

    country: location.country,

    pincode: location.pincode || "—",

    original: location

  }));


  // ----------------------------------
  // TABLE COLUMNS
  // ----------------------------------

  const columns = [

    {
      key: "id",
      label: "Location ID"
    },

    {
      key: "name",
      label: "Location Name"
    },

    {
      key: "category",
      label: "Category",
      render: row => (
        <CategoryBadge category={row.original.location_category} />
      )
    },

    {
      key: "type",
      label: "Location Type"
    },

    {
      key: "belongsTo",
      label: "Belongs To Area"
    },

    {
      key: "disasterText",
      label: "Disaster"
    },

    {
      key: "district",
      label: "District"
    },

    {
      key: "state",
      label: "State"
    },

    {
      key: "country",
      label: "Country"
    },

    {
      key: "pincode",
      label: "Pincode"
    },

    ...(canManage
      ? [
          {
            key: "actions",
            label: "Actions",

            render: row => {
              if (
                isNgo &&
                row.original.location_category !== "operational"
              ) {
                return null;
              }

              return (
                <div className="location-actions">
                  <button
                    type="button"
                    className="location-edit-button"
                    onClick={() => handleEdit(row.original)}
                  >
                    Edit
                  </button>

                  <button
                    type="button"
                    className="location-delete-button"
                    onClick={() => handleDelete(row.original)}
                  >
                    Delete
                  </button>
                </div>
              );
            }
          }
        ]
      : [])

  ];


  // ----------------------------------
  // STATISTICS
  // ----------------------------------

  const totalLocations = locations.length;

  const totalDistricts = new Set(
    locations.map(location => location.district)
  ).size;

  const totalStates = new Set(
    locations.map(location => location.state)
  ).size;


  // ----------------------------------
  // DISASTER-FIRST BROWSER DATA
  // ----------------------------------

  const selectedDisaster = disasters.find(
    disaster => String(disaster.disaster_id) === selectedDisasterId
  );

  const selectedArea = areas.find(
    area => String(area.location_id) === selectedAreaId
  );

  const visibleOperational = operational.filter(
    site => opTypeFilter === "All" || site.location_type === opTypeFilter
  );

  const selectedOp = operational.find(
    site => String(site.location_id) === selectedOpId
  );

  const operationalTypesPresent = [
    ...new Set(operational.map(site => site.location_type))
  ];

  const operationalColumns = [

    { key: "location_name", label: "Location Name" },

    {
      key: "location_type",
      label: "Type",
      render: row => (
        <span className="loc-badge loc-badge-op">
          {row.location_type}
        </span>
      )
    },

    { key: "district", label: "District" },

    {
      key: "shelter_count",
      label: "Shelters"
    },

    {
      key: "volunteer_count",
      label: "Volunteers"
    },

    {
      key: "view",
      label: "Details",
      render: row => (
        <button
          type="button"
          className="location-edit-button"
          onClick={() => setSelectedOpId(String(row.location_id))}
        >
          View details
        </button>
      )
    }

  ];


  // Areas for the "Belongs to affected area" selector in the form.
  const geographicalLocations = locations.filter(
    location => location.location_category !== "operational"
  );


  // ----------------------------------
  // PAGE UI
  // ----------------------------------

  return (

    <div className="module-page locations-page">

      <PageHeader
        title="Location Management"
        description="Start with a disaster, then explore its affected areas and the operational locations inside them."
        action={
          canManage && (

            <button
              type="button"
              className="module-primary-button"
              onClick={handleAdd}
            >
              + Add Location
            </button>

          )
        }
      />


      {notice && (

        <div className="location-message location-success">
          {notice}
        </div>

      )}


      {error && (

        <div className="location-message location-error">
          {error}
        </div>

      )}


      {/* STATISTICS */}

      <StatGrid>

        <StatCard
          label="Total Locations"
          value={totalLocations}
          note="Registered locations"
        />

        <StatCard
          label="Districts"
          value={totalDistricts}
          note="Different districts"
        />

        <StatCard
          label="States"
          value={totalStates}
          note="Different states"
        />

        <StatCard
          label="Search Results"
          value={filteredLocations.length}
          note="Matching locations"
        />

      </StatGrid>


      {/* ADD / EDIT FORM */}

      {showForm && canManage && (

        <SectionCard
          title={
            editingId
              ? "Edit Location"
              : "Add New Location"
          }
        >

          <form
            className="module-form location-form"
            onSubmit={handleSubmit}
          >

            {isNgo ? (
              <p className="full-width module-muted">
                NGOs can manage operational locations within their assigned affected areas.
              </p>
            ) : (
              <label className="full-width">
                Location Category *

                <select
                  name="category"
                  value={formData.category}
                  onChange={handleChange}
                  required
                >
                  <option value="geographical">
                    Geographical area (affected village, town, city, taluk)
                  </option>

                  <option value="operational">
                    Operational location (camp, shelter, home base, distribution point)
                  </option>
                </select>
              </label>
            )}


            <label>
              Location Name *

              <input
                type="text"
                name="location_name"
                value={formData.location_name}
                onChange={handleChange}
                placeholder="Example: Chooralmala"
                maxLength="100"
                required
              />
            </label>


            <label>
              Location Type *

              <select
                name="location_type"
                value={formData.location_type}
                onChange={handleChange}
                required
              >
                {(formData.category === "operational"
                  ? OPERATIONAL_TYPES
                  : GEOGRAPHICAL_TYPES
                ).map(type => (
                  <option key={type} value={type}>
                    {type}
                  </option>
                ))}
              </select>
            </label>


            {formData.category === "operational" ? (

              <label className="full-width">
                Belongs to Affected Area *

                <select
                  name="parent_location_id"
                  value={formData.parent_location_id}
                  onChange={handleChange}
                  required
                >
                  <option value="">Select an affected area</option>

                  {geographicalLocations
                    .filter(area => area.location_id !== editingId)
                    .map(area => (
                      <option
                        key={area.location_id}
                        value={area.location_id}
                      >
                        {area.location_name}, {area.district}
                        {(area.disaster_ids || []).length
                          ? ` (disaster ${area.disaster_ids
                              .map(id => `#${id}`)
                              .join(", ")})`
                          : " (not linked to a disaster)"}
                      </option>
                    ))}
                </select>
              </label>

            ) : (

              <fieldset className="full-width loc-disaster-picker">

                <legend>Affected by Disaster(s)</legend>

                {disasters.length === 0 ? (

                  <p className="module-muted">
                    No disasters are registered yet.
                  </p>

                ) : (

                  disasters.map(disaster => (

                    <label
                      key={disaster.disaster_id}
                      className="loc-check"
                    >
                      <input
                        type="checkbox"
                        checked={formData.disaster_ids.includes(
                          disaster.disaster_id
                        )}
                        onChange={() => toggleDisaster(disaster.disaster_id)}
                      />
                      {disasterLabel(disaster)}
                    </label>

                  ))

                )}

                <small className="module-muted">
                  A disaster's own reported area always stays linked to it.
                </small>

              </fieldset>

            )}


            <label>
              District *

              <input
                type="text"
                name="district"
                value={formData.district}
                onChange={handleChange}
                placeholder="Enter district"
                maxLength="100"
                required
              />
            </label>


            <label>
              State *

              <input
                type="text"
                name="state"
                value={formData.state}
                onChange={handleChange}
                placeholder="Enter state"
                maxLength="100"
                required
              />
            </label>


            <label>
              Country *

              <input
                type="text"
                name="country"
                value={formData.country}
                onChange={handleChange}
                placeholder="Enter country"
                maxLength="100"
                required
              />
            </label>


            <label>
              Pincode

              <input
                type="text"
                name="pincode"
                value={formData.pincode}
                onChange={handleChange}
                placeholder="Enter pincode"
                maxLength="10"
              />
            </label>


            <label>
              Latitude (Optional)

              <input
                type="number"
                name="latitude"
                value={formData.latitude}
                onChange={handleChange}
                placeholder="Example: 11.6854"
                step="any"
                min="-90"
                max="90"
              />
            </label>


            <label>
              Longitude (Optional)

              <input
                type="number"
                name="longitude"
                value={formData.longitude}
                onChange={handleChange}
                placeholder="Example: 76.1320"
                step="any"
                min="-180"
                max="180"
              />
            </label>


            <div className="full-width location-form-actions">

              <button
                type="submit"
                className="module-primary-button"
                disabled={saving}
              >
                {saving
                  ? "Saving..."
                  : editingId
                    ? "Update Location"
                    : "Save Location"}
              </button>


              <button
                type="button"
                className="location-cancel-button"
                onClick={closeForm}
                disabled={saving}
              >
                Cancel
              </button>

            </div>

          </form>

        </SectionCard>

      )}


      {/* DISASTER-FIRST BROWSER */}

      <SectionCard title="Explore by Disaster">

        {browseError && (

          <div className="location-message location-error">
            {browseError}
          </div>

        )}


        {/* Step 1 */}
        <div className="loc-step">

          <div className="loc-step-title">
            <span className="loc-step-number">1</span>
            Select a disaster
          </div>

          {isScoped && disasters.length === 1 ? (<span style={{ display: "block", padding: "10px 12px", background: "#eef5f1", border: "1px solid #cfe0d8", borderRadius: 3, color: "#183746", fontSize: 14 }}><strong>Your assigned disaster:</strong> {disasterLabel(disasters[0])}</span>) : (<select
            className="loc-step-select"
            value={selectedDisasterId}
            onChange={handleDisasterSelect}
          >
            <option value="">Choose a disaster...</option>

            {disasters.map(disaster => (
              <option
                key={disaster.disaster_id}
                value={disaster.disaster_id}
              >
                {disasterLabel(disaster)}
              </option>
            ))}
          </select>)}

        </div>


        {/* Step 2 */}
        {selectedDisasterId && (

          <div className="loc-step">

            <div className="loc-step-title">
              <span className="loc-step-number">2</span>
              Select an affected area
              <CategoryBadge category="geographical" />
            </div>

            {areas.length === 0 ? (

              <p className="module-muted">
                {browseLoading
                  ? "Loading affected areas..."
                  : "No affected areas are linked to this disaster yet. Add or edit a geographical location and tick this disaster."}
              </p>

            ) : (

              <div className="loc-area-grid">

                {areas.map(area => (

                  <button
                    type="button"
                    key={area.location_id}
                    className={
                      "loc-area-card" +
                      (String(area.location_id) === selectedAreaId
                        ? " loc-area-selected"
                        : "")
                    }
                    onClick={() => handleAreaSelect(area.location_id)}
                  >
                    <strong>{area.location_name}</strong>
                    <span>{area.location_type}</span>
                    <span>{area.district}, {area.state}</span>
                    <small>
                      {area.operational_count} operational location
                      {area.operational_count === 1 ? "" : "s"}
                    </small>
                  </button>

                ))}

              </div>

            )}

          </div>

        )}


        {/* Step 3 */}
        {selectedArea && (

          <div className="loc-step">

            <div className="loc-step-title">
              <span className="loc-step-number">3</span>
              Operational locations in {selectedArea.location_name}
              <CategoryBadge category="operational" />
            </div>

            {operational.length > 0 && (

              <SearchFilters>

                <select
                  value={opTypeFilter}
                  onChange={e => setOpTypeFilter(e.target.value)}
                >
                  <option value="All">All operational types</option>

                  {operationalTypesPresent.map(type => (
                    <option key={type} value={type}>{type}</option>
                  ))}
                </select>

              </SearchFilters>

            )}

            {operational.length === 0 ? (

              <p className="module-muted">
                {browseLoading
                  ? "Loading operational locations..."
                  : "No operational locations belong to this area yet."}
              </p>

            ) : (

              <DataTable
                columns={operationalColumns}
                data={visibleOperational}
                rowKey="location_id"
                emptyMessage="No operational locations match this type."
              />

            )}

          </div>

        )}


        {/* Step 4 */}
        {selectedOp && (

          <div className="loc-step">

            <div className="loc-step-title">
              <span className="loc-step-number">4</span>
              Location details
            </div>

            <div className="loc-detail">

              <h3>{selectedOp.location_name}</h3>

              <dl className="loc-detail-list">

                <dt>Category</dt>
                <dd><CategoryBadge category="operational" /></dd>

                <dt>Type</dt>
                <dd>{selectedOp.location_type}</dd>

                <dt>Disaster</dt>
                <dd>
                  {selectedDisaster
                    ? disasterLabel(selectedDisaster)
                    : "—"}
                </dd>

                <dt>Affected area</dt>
                <dd>{selectedOp.parent_location_name || "—"}</dd>

                <dt>District / State</dt>
                <dd>{selectedOp.district}, {selectedOp.state}, {selectedOp.country}</dd>

                <dt>Pincode</dt>
                <dd>{selectedOp.pincode || "—"}</dd>

                <dt>Coordinates</dt>
                <dd>
                  {selectedOp.latitude !== null &&
                  selectedOp.longitude !== null
                    ? `${selectedOp.latitude}, ${selectedOp.longitude}`
                    : "Not recorded"}
                </dd>

                <dt>Shelters here</dt>
                <dd>
                  {selectedOp.shelter_count > 0
                    ? `${selectedOp.shelter_count} (capacity ${selectedOp.shelter_capacity}, occupied ${selectedOp.shelter_occupied}, available ${Math.max(selectedOp.shelter_capacity - selectedOp.shelter_occupied, 0)})`
                    : "None registered"}
                </dd>

                <dt>Volunteers based here</dt>
                <dd>{selectedOp.volunteer_count}</dd>

                <dt>Resource items stored</dt>
                <dd>{selectedOp.resource_count}</dd>

              </dl>

            </div>

          </div>

        )}

      </SectionCard>


      {/* LOCATION LIST */}

      <SectionCard title="All Registered Locations">

        <SearchFilters>

          <input
            type="text"
            placeholder="Search by name, area, district, state or pincode..."
            value={search}
            onChange={e => setSearch(e.target.value)}
          />

          <select
            value={typeFilter}
            onChange={e => setTypeFilter(e.target.value)}
          >

            <option value="All">
              All Location Types
            </option>

            {locationTypes.map(type => (

              <option key={type} value={type}>
                {type}
              </option>

            ))}

          </select>

        </SearchFilters>


        {loading ? (

          <p className="module-muted">
            Loading locations...
          </p>

        ) : (

          <DataTable
            columns={columns}
            data={tableData}
            rowKey="locationId"
            emptyMessage="No locations found."
          />

        )}

      </SectionCard>


      {!canManage && (

        <p className="module-muted location-view-note">
          You have view-only access to Location Management.
        </p>

      )}

    </div>

  );

}

export default Locations;
