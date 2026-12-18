import { useEffect, useMemo, useState } from "react";

import {
  DataTable,
  PageHeader,
  SearchFilters,
  SectionCard,
  StatGrid,
  StatCard,
  StatusBadge
} from "../../components/ModuleUI";

import { apiRequest } from "../../services/api";
import { useAuth } from "../../context/AuthContext";

import "../../styles/Modules.css";
import "./Shelters.css";


// An area is "nearly full" from this occupancy percentage upward.
const NEAR_FULL_PERCENT = 80;

// Operational site types where a shelter can be placed (besides the
// affected area itself).
const SHELTER_SITE_TYPES = ["Relief Camp Site", "Shelter"];

const emptyForm = {
  disaster_id: "",
  area_id: "",
  location_id: "",
  shelter_name: "",
  address: "",
  capacity: "",
  occupied_count: "0",
  contact_person: "",
  contact_phone: "",
  status: "operational"
};


function formatNumber(value) {

  return Number(value || 0).toLocaleString("en-IN");

}


function disasterLabel(disaster) {

  return `#${disaster.disaster_id} ${disaster.disaster_type} - ` +
    `${disaster.location_name || "Unknown area"} ` +
    `(${disaster.severity}, ${disaster.status})`;

}


// Decide whether an area needs additional shelters.
// Rule (shown on the page): the area has no shelter, OR no operational
// shelter has free space, OR overall occupancy is at least 80%.
function getAreaNeed(stats) {

  if (stats.count === 0) {
    return { needs: true, label: "No shelters" };
  }

  if (stats.openWithSpace === 0) {
    return { needs: true, label: "No open space" };
  }

  if (stats.percent >= NEAR_FULL_PERCENT) {
    return { needs: true, label: `Nearly full (${stats.percent}%)` };
  }

  return { needs: false, label: "Adequate" };

}


function Shelters() {

  const { user } = useAuth();

  const role = user?.role?.toLowerCase();

  // Coordinators and NGOs only ever receive their assigned disasters.
  const isScoped = ["coordinator", "ngo"].includes(role);

  const isVolunteer = role === "volunteer";

  const canManage = [
    "admin",
    "coordinator",
    "ngo"
  ].includes(role);


  // ----------------------------------------
  // DATA
  // ----------------------------------------

  const [shelters, setShelters] = useState([]);

  const [locations, setLocations] = useState([]);

  const [disasters, setDisasters] = useState([]);

  const [assignedLocation, setAssignedLocation] = useState(null);


  // ----------------------------------------
  // FILTERS
  // ----------------------------------------

  // Admin / coordinator / NGO: choose a disaster first, then an area.
  //   selectedDisasterId: "" (nothing chosen), "all", or a disaster id
  //   selectedAreaId:     "All" or an affected-area id
  const [selectedDisasterId, setSelectedDisasterId] = useState("");

  const [selectedAreaId, setSelectedAreaId] = useState("All");

  // Volunteer: the backend assigns their location automatically.
  const [selectedLocationId, setSelectedLocationId] = useState("");

  const [search, setSearch] = useState("");

  const [statusFilter, setStatusFilter] = useState("All");


  // ----------------------------------------
  // FORM AND REQUEST STATE
  // ----------------------------------------

  const [loading, setLoading] = useState(true);

  const [saving, setSaving] = useState(false);

  const [deletingId, setDeletingId] = useState(null);

  const [error, setError] = useState("");

  const [notice, setNotice] = useState("");

  const [showForm, setShowForm] = useState(false);

  const [editingId, setEditingId] = useState(null);

  const [formData, setFormData] = useState(emptyForm);


  // ----------------------------------------
  // LOAD DATA
  // ----------------------------------------

  const loadData = async () => {

    try {

      setLoading(true);

      setError("");

      const shelterResponse = await apiRequest("/shelters");

      setShelters(shelterResponse.data || []);

      const scope = shelterResponse.scope || {};

      setAssignedLocation(scope.assigned_location || null);


      if (isVolunteer) {

        // The server already restricts this volunteer's shelter data.
        setSelectedLocationId(
          scope.assigned_location_id
            ? String(scope.assigned_location_id)
            : ""
        );

        // Do not fetch the global location list for volunteers.
        setLocations([]);

      } else {

        // Managers use the shared Location Management and Disaster APIs.
        const [locationResponse, disasterResponse] = await Promise.all([
          apiRequest("/locations"),
          apiRequest("/disasters")
        ]);

        setLocations(locationResponse.data || []);

        setDisasters(disasterResponse.data || []);

      }

    } catch (err) {

      setError(
        err.message || "Unable to load shelter information."
      );

    } finally {

      setLoading(false);

    }

  };


  useEffect(() => {
    loadData();
  }, []);


  // ----------------------------------------
  // DISASTER -> AFFECTED AREAS
  // ----------------------------------------

  // Affected (geographical) areas that belong to the selected disaster.
  const areaList = useMemo(() => {

    if (isVolunteer || !selectedDisasterId) {
      return [];
    }

    return locations.filter(location =>
      location.location_category !== "operational" &&
      (
        selectedDisasterId === "all" ||
        (location.disaster_ids || []).includes(
          Number(selectedDisasterId)
        )
      )
    );

  }, [isVolunteer, locations, selectedDisasterId]);


  const selectedDisaster = disasters.find(
    disaster => String(disaster.disaster_id) === selectedDisasterId
  ) || null;


  const selectedArea = areaList.find(
    area => String(area.location_id) === selectedAreaId
  ) || null;


  const selectedLocation = isVolunteer
    ? assignedLocation
    : selectedArea;


  const locationSelected = isVolunteer
    ? true
    : selectedDisasterId !== "";


  // ----------------------------------------
  // SHELTERS OF THE SELECTED DISASTER / AREA
  // ----------------------------------------

  // Shelters whose affected area belongs to the selected disaster.
  const disasterShelters = useMemo(() => {

    if (isVolunteer) {
      return shelters;
    }

    const areaIds = new Set(
      areaList.map(area => area.location_id)
    );

    return shelters.filter(
      shelter => areaIds.has(shelter.area_id)
    );

  }, [isVolunteer, shelters, areaList]);


  const locationShelters = useMemo(() => {

    if (isVolunteer) {

      if (!selectedLocationId) {
        return shelters;
      }

      return shelters.filter(
        shelter =>
          String(shelter.location_id) === selectedLocationId
      );

    }

    if (selectedAreaId === "All") {
      return disasterShelters;
    }

    return disasterShelters.filter(
      shelter => String(shelter.area_id) === selectedAreaId
    );

  }, [
    isVolunteer,
    shelters,
    selectedLocationId,
    disasterShelters,
    selectedAreaId
  ]);


  // ----------------------------------------
  // SEARCH AND STATUS FILTER
  // ----------------------------------------

  const filteredShelters = useMemo(() => {

    return locationShelters.filter(shelter => {

      const searchText = search.toLowerCase().trim();

      const searchableValues = [
        shelter.shelter_id,
        shelter.shelter_name,
        shelter.location_name,
        shelter.area_name,
        shelter.district,
        shelter.state,
        shelter.address
      ];

      const matchesSearch = searchableValues.some(value =>
        String(value || "")
          .toLowerCase()
          .includes(searchText)
      );

      const matchesStatus =
        statusFilter === "All" ||
        shelter.status === statusFilter;

      return matchesSearch && matchesStatus;

    });

  }, [
    locationShelters,
    search,
    statusFilter
  ]);


  // ----------------------------------------
  // STATISTICS FOR THE SELECTED AREA(S)
  // ----------------------------------------

  const totalShelters = locationShelters.length;

  const operationalShelters = locationShelters.filter(
    shelter => shelter.status === "operational"
  ).length;

  const totalCapacity = locationShelters.reduce(
    (sum, shelter) =>
      sum + Number(shelter.capacity || 0),
    0
  );

  const totalOccupied = locationShelters.reduce(
    (sum, shelter) =>
      sum + Number(shelter.occupied_count || 0),
    0
  );

  const totalAvailable = locationShelters.reduce(
    (sum, shelter) =>
      sum + Number(shelter.available || 0),
    0
  );

  const occupancyPercentage = totalCapacity > 0
    ? Math.round((totalOccupied / totalCapacity) * 100)
    : 0;


  // ----------------------------------------
  // CAPACITY BY AFFECTED AREA
  // ----------------------------------------

  const areaRows = areaList.map(area => {

    const areaShelters = disasterShelters.filter(
      shelter => shelter.area_id === area.location_id
    );

    const capacity = areaShelters.reduce(
      (sum, shelter) => sum + Number(shelter.capacity || 0), 0
    );

    const occupied = areaShelters.reduce(
      (sum, shelter) => sum + Number(shelter.occupied_count || 0), 0
    );

    const stats = {
      count: areaShelters.length,
      capacity,
      occupied,
      available: areaShelters.reduce(
        (sum, shelter) => sum + Number(shelter.available || 0), 0
      ),
      percent: capacity > 0
        ? Math.round((occupied / capacity) * 100)
        : 0,
      openWithSpace: areaShelters.filter(
        shelter =>
          shelter.status === "operational" &&
          Number(shelter.available || 0) > 0
      ).length
    };

    return {
      areaId: area.location_id,
      name: area.location_name,
      district: area.district,
      ...stats,
      need: getAreaNeed(stats),
      original: area
    };

  });


  const areasNeedingShelters = areaRows.filter(row => row.need.needs);


  const areaColumns = [

    {
      key: "name",
      label: "Affected Area"
    },

    {
      key: "district",
      label: "District"
    },

    {
      key: "count",
      label: "Shelters"
    },

    {
      key: "capacity",
      label: "Capacity"
    },

    {
      key: "occupied",
      label: "Occupied"
    },

    {
      key: "available",
      label: "Available"
    },

    {
      key: "percent",
      label: "Occupancy",
      render: row => `${row.percent}%`
    },

    {
      key: "need",
      label: "Shelter Need",
      render: row => (
        <span
          className={
            "shelter-need " +
            (row.need.needs ? "shelter-need-yes" : "shelter-need-ok")
          }
        >
          {row.need.needs ? "Needs more shelters: " : ""}
          {row.need.label}
        </span>
      )
    },

    {
      key: "areaActions",
      label: "Actions",
      render: row => (
        <div className="shelter-actions">

          <button
            type="button"
            className="shelter-edit-button"
            onClick={() => setSelectedAreaId(String(row.areaId))}
          >
            View shelters
          </button>

          {canManage && (
            <button
              type="button"
              className="shelter-edit-button"
              onClick={() => handleAdd(row.areaId)}
            >
              + Add shelter
            </button>
          )}

        </div>
      )
    }

  ];


  // ----------------------------------------
  // SELECTION HANDLERS
  // ----------------------------------------

  const handleDisasterSelect = (e) => {

    // Changing the disaster resets the area, so areas and shelters
    // of different disasters are never mixed.
    setSelectedDisasterId(e.target.value);

    setSelectedAreaId("All");

    setSearch("");

    setStatusFilter("All");

  };

  // One assigned disaster: open it straight away instead of asking the user to pick.
  useEffect(() => {
    if (isScoped && disasters.length === 1 && !selectedDisasterId) handleDisasterSelect({ target: { value: String(disasters[0].disaster_id) } });
  }, [isScoped, disasters, selectedDisasterId]);


  // ----------------------------------------
  // FORM LISTS (disaster -> area -> shelter site)
  // ----------------------------------------

  const formDisasterAreas = locations.filter(location =>
    location.location_category !== "operational" &&
    formData.disaster_id !== "" &&
    (location.disaster_ids || []).includes(
      Number(formData.disaster_id)
    )
  );


  const formSites = formData.area_id === ""
    ? []
    : locations.filter(location =>
        String(location.parent_location_id) === formData.area_id &&
        SHELTER_SITE_TYPES.includes(location.location_type)
      );


  // When editing an older shelter that sits at a site no longer offered
  // (for example a volunteer home base), keep its current site selectable
  // so it can still be edited without moving it.
  const currentSite = editingId !== null
    ? locations.find(
        location => String(location.location_id) === formData.location_id
      )
    : null;

  const currentSiteMissing =
    currentSite &&
    String(currentSite.location_id) !== formData.area_id &&
    !formSites.some(site => site.location_id === currentSite.location_id);


  // ----------------------------------------
  // HANDLE INPUTS
  // ----------------------------------------

  const handleChange = (e) => {

    const { name, value } = e.target;

    setFormData(previous => {

      const next = { ...previous, [name]: value };

      // Disaster -> area -> site: changing a step resets the steps below.
      if (name === "disaster_id") {
        next.area_id = "";
        next.location_id = "";
      }

      if (name === "area_id") {
        // Default shelter site = the affected area itself.
        next.location_id = value;
      }

      return next;

    });

  };


  // ----------------------------------------
  // OPEN ADD FORM
  // ----------------------------------------

  // presetAreaId (optional) comes from the "+ Add shelter" button of an
  // area row. Otherwise the current disaster / area selection is used.
  const handleAdd = (presetAreaId) => {

    setEditingId(null);

    const areaId = typeof presetAreaId === "number"
      ? String(presetAreaId)
      : selectedAreaId !== "All"
        ? selectedAreaId
        : "";

    setFormData({
      ...emptyForm,

      disaster_id:
        selectedDisasterId && selectedDisasterId !== "all"
          ? selectedDisasterId
          : "",

      area_id: areaId,

      location_id: areaId
    });

    setError("");

    setNotice("");

    setShowForm(true);

    window.scrollTo({ top: document.body.scrollHeight, behavior: "smooth" });

  };


  // ----------------------------------------
  // OPEN EDIT FORM
  // ----------------------------------------

  const handleEdit = (shelter) => {

    setEditingId(shelter.shelter_id);

    // Work out the disaster and area of this shelter.
    const shelterArea = locations.find(
      location => location.location_id === shelter.area_id
    );

    const areaDisasters = shelterArea?.disaster_ids || [];

    const editDisasterId =
      selectedDisasterId &&
      selectedDisasterId !== "all" &&
      areaDisasters.includes(Number(selectedDisasterId))
        ? selectedDisasterId
        : areaDisasters.length
          ? String(areaDisasters[0])
          : "";

    setFormData({

      disaster_id: editDisasterId,

      area_id: shelter.area_id ? String(shelter.area_id) : "",

      location_id: String(shelter.location_id),

      shelter_name: shelter.shelter_name || "",

      address: shelter.address || "",

      capacity: String(shelter.capacity),

      occupied_count: String(shelter.occupied_count),

      contact_person: shelter.contact_person || "",

      contact_phone: shelter.contact_phone || "",

      status: shelter.status || "operational"

    });

    setError("");

    setNotice("");

    setShowForm(true);

  };


  // ----------------------------------------
  // CLOSE FORM
  // ----------------------------------------

  const closeForm = () => {

    setShowForm(false);

    setEditingId(null);

    setFormData({ ...emptyForm });

    setError("");

  };


  // ----------------------------------------
  // ADD / UPDATE SHELTER
  // ----------------------------------------

  const handleSubmit = async (e) => {

    e.preventDefault();

    setError("");

    setNotice("");


    const capacity = Number(formData.capacity);

    const occupiedCount = Number(formData.occupied_count);


    if (!formData.disaster_id) {

      setError("Please select the disaster this shelter supports.");

      return;
    }


    if (!formData.area_id) {

      setError("Please select the affected area.");

      return;
    }


    if (!formData.location_id) {

      setError("Please select the shelter site.");

      return;
    }


    if (!Number.isInteger(capacity) || capacity <= 0) {

      setError("Capacity must be a positive whole number.");

      return;
    }


    if (
      !Number.isInteger(occupiedCount) ||
      occupiedCount < 0
    ) {

      setError("Occupied spaces must be a non-negative whole number.");

      return;
    }


    if (occupiedCount > capacity) {

      setError("Occupied spaces cannot exceed total capacity.");

      return;
    }


    // disaster_id and area_id only guide the selection; the shelter
    // itself is saved against its site (location_id).
    const payload = {

      location_id: Number(formData.location_id),

      shelter_name: formData.shelter_name,

      address: formData.address,

      capacity,

      occupied_count: occupiedCount,

      contact_person: formData.contact_person,

      contact_phone: formData.contact_phone,

      status: formData.status

    };


    try {

      setSaving(true);

      const isEditing = editingId !== null;

      const response = await apiRequest(
        isEditing
          ? `/shelters/${editingId}`
          : "/shelters",
        {
          method: isEditing ? "PUT" : "POST",
          body: JSON.stringify(payload)
        }
      );


      setNotice(
        response.message ||
        (
          isEditing
            ? "Shelter updated successfully."
            : "Shelter added successfully."
        )
      );

      setShowForm(false);

      setEditingId(null);

      setFormData({ ...emptyForm });

      await loadData();

    } catch (err) {

      setError(
        err.message || "Unable to save shelter."
      );

    } finally {

      setSaving(false);

    }

  };


  // ----------------------------------------
  // DELETE SHELTER
  // ----------------------------------------

  const handleDelete = async (shelter) => {

    const confirmed = window.confirm(
      `Are you sure you want to delete "${shelter.shelter_name}"?`
    );

    if (!confirmed) return;


    try {

      setDeletingId(shelter.shelter_id);

      setError("");

      setNotice("");

      const response = await apiRequest(
        `/shelters/${shelter.shelter_id}`,
        {
          method: "DELETE"
        }
      );

      setNotice(
        response.message || "Shelter deleted successfully."
      );

      await loadData();

    } catch (err) {

      setError(
        err.message || "Unable to delete shelter."
      );

    } finally {

      setDeletingId(null);

    }

  };


  // ----------------------------------------
  // SHELTER TABLE DATA
  // ----------------------------------------

  const tableData = filteredShelters.map(shelter => ({

    shelterId: shelter.shelter_id,

    id: `S${String(shelter.shelter_id).padStart(3, "0")}`,

    name: shelter.shelter_name,

    location: shelter.location_name || "Unknown",

    area: shelter.area_name,

    capacity: shelter.capacity,

    occupied: shelter.occupied_count,

    occupancySource: shelter.occupancy_source,

    occupancyVerifiedAt: shelter.occupancy_verified_at,

    available: shelter.available,

    status: shelter.status,

    original: shelter

  }));


  // ----------------------------------------
  // TABLE COLUMNS
  // ----------------------------------------

  const columns = [

    {
      key: "id",
      label: "Shelter ID"
    },

    {
      key: "name",
      label: "Shelter Name"
    },

    // Admin and coordinator can see area details.
    ...(isVolunteer
      ? []
      : [
          {
            key: "location",
            label: "Location",
            render: row => (
              <>
                {row.location}

                {row.area && row.area !== row.location && (
                  <small className="shelter-area-note">
                    {" "}in {row.area}
                  </small>
                )}
              </>
            )
          }
        ]
    ),

    {
      key: "capacity",
      label: "Capacity"
    },

    {
      key: "occupied",
      label: "Occupied",
      render: row => (
        <>
          {row.occupied}

          <small className="shelter-area-note" style={{ display: "block" }}>
            {row.occupancySource === "volunteer_report"
              ? `Volunteer report, approved${row.occupancyVerifiedAt
                  ? ` ${new Date(row.occupancyVerifiedAt).toLocaleDateString("en-IN")}`
                  : ""}`
              : "Entered manually"}
          </small>
        </>
      )
    },

    {
      key: "available",
      label: "Available"
    },

    {
      key: "status",
      label: "Status",
      render: row => (
        <StatusBadge
          status={row.status.replaceAll("_", " ")}
        />
      )
    },

    ...(canManage
      ? [
          {
            key: "actions",
            label: "Actions",
            render: row => (
              <div className="shelter-actions">

                <button
                  type="button"
                  className="shelter-edit-button"
                  onClick={() => handleEdit(row.original)}
                >
                  Edit
                </button>

                <button
                  type="button"
                  className="shelter-delete-button"
                  onClick={() => handleDelete(row.original)}
                  disabled={deletingId === row.shelterId}
                >
                  {deletingId === row.shelterId
                    ? "Deleting..."
                    : "Delete"}
                </button>

              </div>
            )
          }
        ]
      : [])

  ];


  // ----------------------------------------
  // PAGE UI
  // ----------------------------------------

  return (

    <div className="module-page shelters-page">

      <PageHeader
        title="Shelter Management"
        description="Choose a disaster, then an affected area, to monitor shelter capacity, occupancy and availability."
        action={
          canManage && (

            <button
              type="button"
              className="module-primary-button"
              onClick={handleAdd}
            >
              + Add Shelter
            </button>

          )
        }
      />


      {notice && (
        <div className="shelter-notice">
          {notice}
        </div>
      )}


      {error && (
        <div className="shelter-error">
          {error}
        </div>
      )}


      {/* VOLUNTEER LOCATION */}

      {isVolunteer && (

        <div className="shelter-location-banner">

          <div>
            <span>Your Volunteer Location</span>

            <h2>
              {assignedLocation
                ? assignedLocation.location_name
                : "Location not assigned"}
            </h2>

            {assignedLocation && (

              <p>
                {[
                  assignedLocation.district,
                  assignedLocation.state
                ].filter(Boolean).join(", ")}
              </p>

            )}

          </div>

          <span className="shelter-scope-label">
            Location-specific view
          </span>

        </div>

      )}


      {/* DISASTER AND AREA SELECTOR FOR ADMIN / COORDINATOR / NGO */}

      {!isVolunteer && (

        <SectionCard title="Select Disaster and Affected Area">

          <div className="shelter-location-filter">

            <label htmlFor="shelter-disaster-filter">
              1. Disaster
            </label>

            {isScoped && disasters.length === 1 ? (<span style={{ display: "block", padding: "10px 12px", background: "#eef5f1", border: "1px solid #cfe0d8", borderRadius: 3, color: "#183746", fontSize: 14 }}><strong>Your assigned disaster:</strong> {disasterLabel(disasters[0])}</span>) : (<select
              id="shelter-disaster-filter"
              value={selectedDisasterId}
              onChange={handleDisasterSelect}
            >

              <option value="">
                Select a disaster
              </option>

              <option value="all">
                All disasters (overview)
              </option>

              {disasters.map(disaster => (

                <option
                  key={disaster.disaster_id}
                  value={String(disaster.disaster_id)}
                >
                  {disasterLabel(disaster)}
                </option>

              ))}

            </select>)}


            {selectedDisasterId && (

              <>

                <label htmlFor="shelter-area-filter">
                  2. Affected area
                </label>

                <select
                  id="shelter-area-filter"
                  value={selectedAreaId}
                  onChange={e => setSelectedAreaId(e.target.value)}
                >

                  <option value="All">
                    All affected areas of this disaster
                  </option>

                  {areaList.map(area => (

                    <option
                      key={area.location_id}
                      value={String(area.location_id)}
                    >
                      {area.location_name}, {area.district}, {area.state}
                    </option>

                  ))}

                </select>

              </>

            )}

            {!selectedDisasterId && (

              <p className="shelter-filter-hint">
                Choose a disaster to see its affected areas and their shelters.
                All statistics below follow your selection.
              </p>

            )}

          </div>

        </SectionCard>

      )}


      {/* LOADING */}

      {loading ? (

        <SectionCard title="Shelter Information">

          <p className="module-muted">
            Loading location-wise shelter information...
          </p>

        </SectionCard>

      ) : (

        <>

          {/* VOLUNTEER WITH NO LINKED LOCATION */}

          {isVolunteer && !assignedLocation && (

            <div className="shelter-empty-location">

              <h3>Volunteer location not linked</h3>

              <p>
                Your volunteer account is not connected to a registered
                location. Please ask an administrator or coordinator
                to update your volunteer profile with your location
                and account email.
              </p>

            </div>

          )}


          {/* NO DISASTER CHOSEN YET */}

          {!isVolunteer && !selectedDisasterId && (

            <div className="shelter-empty-location">

              <h3>Select a disaster</h3>

              <p>
                Choose a disaster above to view its affected areas,
                shelters, occupancy and available spaces.
              </p>

            </div>

          )}


          {/* LOCATION-SPECIFIC INFORMATION */}

          {locationSelected && (!isVolunteer || assignedLocation) && (

            <>

              <div className="shelter-current-location">

                <span>
                  {!isVolunteer && selectedAreaId === "All"
                    ? "Showing combined information"
                    : "Currently monitoring"}
                </span>

                <strong>
                  {isVolunteer
                    ? assignedLocation?.location_name
                    : selectedAreaId === "All"
                      ? selectedDisaster
                        ? `All areas of ${disasterLabel(selectedDisaster)}`
                        : "All disasters"
                      : selectedLocation?.location_name}
                </strong>

                {selectedLocation && (

                  <small>
                    {[
                      selectedLocation.district,
                      selectedLocation.state
                    ].filter(Boolean).join(", ")}
                  </small>

                )}

              </div>


              {/* LOCATION-WISE STATISTICS */}

              <StatGrid>

                <StatCard
                  label="Total Shelters"
                  value={formatNumber(totalShelters)}
                  note={isVolunteer ? "In your location" : "In selected area"}
                />

                <StatCard
                  label="Operational Shelters"
                  value={formatNumber(operationalShelters)}
                  note="Currently operational"
                />

                <StatCard
                  label="Occupied Spaces"
                  value={formatNumber(totalOccupied)}
                  note={`Out of ${formatNumber(totalCapacity)} capacity`}
                />

                <StatCard
                  label="Available Spaces"
                  value={formatNumber(totalAvailable)}
                  note={`${occupancyPercentage}% occupancy`}
                />

              </StatGrid>


              {/* CAPACITY BY AFFECTED AREA */}

              {!isVolunteer && (

                <SectionCard title="Shelter Capacity by Affected Area">

                  {areasNeedingShelters.length > 0 && (

                    <div className="shelter-need-alert">

                      <strong>
                        {areasNeedingShelters.length} area
                        {areasNeedingShelters.length === 1 ? "" : "s"} may
                        need additional shelters:
                      </strong>{" "}

                      {areasNeedingShelters
                        .map(row => row.name)
                        .join(", ")}

                    </div>

                  )}

                  <p className="shelter-section-description">
                    An area is flagged when it has no shelter, no open
                    shelter with free space, or occupancy of
                    {" "}{NEAR_FULL_PERCENT}% or more. Select
                    {" "}"View shelters" to focus on one area.
                  </p>

                  <div className="shelter-overview-table">

                    <DataTable
                      columns={areaColumns}
                      data={areaRows}
                      rowKey="areaId"
                      emptyMessage="No affected areas are linked to this disaster yet. Link them in Location Management."
                    />

                  </div>

                </SectionCard>

              )}


              {/* SHELTER LIST */}

              <SectionCard title="Shelter List">

                <SearchFilters>

                  <input
                    type="search"
                    placeholder="Search shelter name or address..."
                    value={search}
                    onChange={e => setSearch(e.target.value)}
                  />


                  <select
                    value={statusFilter}
                    onChange={e => setStatusFilter(e.target.value)}
                  >

                    <option value="All">
                      All Statuses
                    </option>

                    <option value="operational">
                      Operational
                    </option>

                    <option value="full">
                      Full
                    </option>

                    <option value="temporarily_closed">
                      Temporarily Closed
                    </option>

                  </select>


                  {canManage && (

                    <button
                      type="button"
                      className="module-primary-button"
                      onClick={() => handleAdd()}
                    >
                      + Add Shelter
                    </button>

                  )}

                </SearchFilters>


                <DataTable
                  columns={columns}
                  data={tableData}
                  rowKey="shelterId"
                  emptyMessage="No shelters found for this selection."
                />

              </SectionCard>

            </>

          )}

        </>

      )}


      {/* ADD / EDIT SHELTER */}

      {showForm && canManage && (

        <SectionCard
          title={
            editingId
              ? "Edit Shelter"
              : "Add New Shelter"
          }
        >

          {locations.length === 0 ? (

            <div className="shelter-empty-location">

              No registered locations found.
              Add a location in Location Management first.

            </div>

          ) : (

            <form
              className="module-form shelter-form"
              onSubmit={handleSubmit}
            >

              <label>
                Shelter Name *

                <input
                  type="text"
                  name="shelter_name"
                  value={formData.shelter_name}
                  onChange={handleChange}
                  maxLength="150"
                  required
                />

              </label>


              <label>
                Disaster *

                <select
                  name="disaster_id"
                  value={formData.disaster_id}
                  onChange={handleChange}
                  required
                >

                  <option value="">
                    Select Disaster
                  </option>

                  {disasters.map(disaster => (

                    <option
                      key={disaster.disaster_id}
                      value={disaster.disaster_id}
                    >
                      {disasterLabel(disaster)}
                    </option>

                  ))}

                </select>

              </label>


              <label>
                Affected Area *

                <select
                  name="area_id"
                  value={formData.area_id}
                  onChange={handleChange}
                  disabled={!formData.disaster_id}
                  required
                >

                  <option value="">
                    {formData.disaster_id
                      ? "Select Affected Area"
                      : "Select a disaster first"}
                  </option>

                  {formDisasterAreas.map(area => (

                    <option
                      key={area.location_id}
                      value={area.location_id}
                    >
                      {area.location_name}, {area.district}
                    </option>

                  ))}

                </select>

              </label>


              <label className="shelter-full-width">
                Shelter Site *

                <select
                  name="location_id"
                  value={formData.location_id}
                  onChange={handleChange}
                  disabled={!formData.area_id}
                  required
                >

                  <option value="">
                    {formData.area_id
                      ? "Select Shelter Site"
                      : "Select an affected area first"}
                  </option>

                  {formData.area_id && (

                    <option value={formData.area_id}>
                      The affected area itself
                    </option>

                  )}

                  {formSites.map(site => (

                    <option
                      key={site.location_id}
                      value={site.location_id}
                    >
                      {site.location_name} ({site.location_type})
                    </option>

                  ))}

                  {currentSiteMissing && (

                    <option value={currentSite.location_id}>
                      {currentSite.location_name} (current location)
                    </option>

                  )}

                </select>

              </label>


              <label className="shelter-full-width">
                Address

                <textarea
                  name="address"
                  value={formData.address}
                  onChange={handleChange}
                  rows="3"
                />

              </label>


              <label>
                Total Capacity *

                <input
                  type="number"
                  name="capacity"
                  min="1"
                  step="1"
                  value={formData.capacity}
                  onChange={handleChange}
                  required
                />

              </label>


              <label>
                Occupied Spaces *

                <input
                  type="number"
                  name="occupied_count"
                  min="0"
                  step="1"
                  value={formData.occupied_count}
                  onChange={handleChange}
                  required
                />

              </label>


              <label>
                Contact Person

                <input
                  type="text"
                  name="contact_person"
                  value={formData.contact_person}
                  onChange={handleChange}
                  maxLength="100"
                />

              </label>


              <label>
                Contact Phone

                <input
                  type="tel"
                  name="contact_phone"
                  value={formData.contact_phone}
                  onChange={handleChange}
                  maxLength="20"
                />

              </label>


              <label>
                Status

                <select
                  name="status"
                  value={formData.status}
                  onChange={handleChange}
                >

                  <option value="operational">
                    Operational
                  </option>

                  <option value="full">
                    Full
                  </option>

                  <option value="temporarily_closed">
                    Temporarily Closed
                  </option>

                </select>

              </label>


              <div className="shelter-form-actions shelter-full-width">

                <button
                  type="submit"
                  className="module-primary-button"
                  disabled={saving}
                >
                  {saving
                    ? "Saving..."
                    : editingId
                      ? "Update Shelter"
                      : "Save Shelter"}
                </button>


                <button
                  type="button"
                  className="shelter-cancel-button"
                  onClick={closeForm}
                  disabled={saving}
                >
                  Cancel
                </button>

              </div>

            </form>

          )}

        </SectionCard>

      )}

    </div>

  );

}


export default Shelters;