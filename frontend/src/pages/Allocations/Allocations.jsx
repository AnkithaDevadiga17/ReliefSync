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
import "./Allocations.css";


const emptyForm = {
  disaster_id: "",
  area_id: "",
  destination: "",
  resource_id: "",
  quantity_allocated: "",
  notes: ""
};


const allocationStatuses = [
  "pending",
  "approved",
  "dispatched",
  "delivered",
  "cancelled"
];


function formatDate(value) {

  if (!value) return "—";

  const parsed = new Date(value);

  if (Number.isNaN(parsed.getTime())) {
    return value;
  }

  return parsed.toLocaleString("en-IN", {
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit"
  });

}


function disasterLabel(disaster) {

  return `#${disaster.disaster_id} ${disaster.disaster_type} - ` +
    `${disaster.location_name || "Unknown area"} ` +
    `(${disaster.severity}, ${disaster.status})`;

}


function displayLabel(value) {

  if (!value) return "—";

  return value
    .replaceAll("_", " ")
    .replace(/\b\w/g, char => char.toUpperCase());

}


function Allocations() {

  const { user } = useAuth();

  const role = user?.role?.toLowerCase();

  // Coordinators and NGOs only ever receive their assigned disasters.
  const isScoped = ["coordinator", "ngo"].includes(role);

  const canManage = [
    "admin",
    "coordinator",
    "ngo"
  ].includes(role);

  const isCoordinator = role === "coordinator";


  // ----------------------------------------
  // DATA
  // ----------------------------------------

  const [locations, setLocations] = useState([]);

  const [disasters, setDisasters] = useState([]);

  const [resources, setResources] = useState([]);

  const [allocations, setAllocations] = useState([]);

  const [shelters, setShelters] = useState([]);
  const [transportVolunteers, setTransportVolunteers] = useState({});
  const [selectedVolunteer, setSelectedVolunteer] = useState({});
  const [deliveryInstructions, setDeliveryInstructions] = useState({});


  // ----------------------------------------
  // DISASTER AND AFFECTED AREA FILTER
  // ----------------------------------------

  //   selectedDisasterId: "" (nothing chosen), "all", or a disaster id
  //   selectedAreaId:     "All" or an affected-area id
  const [selectedDisasterId, setSelectedDisasterId] = useState("");

  const [selectedAreaId, setSelectedAreaId] = useState("All");


  // ----------------------------------------
  // SEARCH AND FILTER
  // ----------------------------------------

  const [search, setSearch] = useState("");

  const [statusFilter, setStatusFilter] = useState("All");


  // ----------------------------------------
  // FORM
  // ----------------------------------------

  const [showForm, setShowForm] = useState(false);

  const [formData, setFormData] = useState(emptyForm);


  // ----------------------------------------
  // REQUEST STATE
  // ----------------------------------------

  const [loading, setLoading] = useState(true);

  const [saving, setSaving] = useState(false);

  const [updatingId, setUpdatingId] = useState(null);

  const [deletingId, setDeletingId] = useState(null);
  const [assigningId, setAssigningId] = useState(null);

  const [error, setError] = useState("");

  const [notice, setNotice] = useState("");


  // ----------------------------------------
  // LOAD ALLOCATIONS FOR THE CURRENT SELECTION
  // ----------------------------------------

  const loadAllocations = async (disasterId, areaId) => {

    if (!disasterId) {

      setAllocations([]);

      return;
    }

    const params = [];

    if (disasterId !== "all") {
      params.push(`disaster_id=${encodeURIComponent(disasterId)}`);
    }

    if (areaId && areaId !== "All") {
      params.push(`area_id=${encodeURIComponent(areaId)}`);
    }

    const response = await apiRequest(
      params.length
        ? `/allocations?${params.join("&")}`
        : "/allocations"
    );

    setAllocations(response.data || []);

  };


  // ----------------------------------------
  // STOCK OF THE AREA CHOSEN IN THE FORM
  // ----------------------------------------

  const loadFormResources = async (disasterId, areaId) => {

    if (!disasterId || !areaId) {

      setResources([]);

      return;
    }

    try {

      const response = await apiRequest(
        `/resources?disaster_id=${encodeURIComponent(disasterId)}` +
          `&location_id=${encodeURIComponent(areaId)}`
      );

      setResources(response.data || []);

    } catch (err) {

      setResources([]);

      setError(
        err.message || "Unable to load resources for this area."
      );

    }

  };


  // ----------------------------------------
  // INITIAL PAGE LOAD
  // ----------------------------------------

  const loadPage = async () => {

    try {

      setLoading(true);

      setError("");

      const [locationResponse, disasterResponse, shelterResponse] =
        await Promise.all([

          apiRequest("/locations"),

          apiRequest("/disasters"),

          apiRequest("/shelters")

        ]);


      setLocations(locationResponse.data || []);

      setDisasters(disasterResponse.data || []);

      setShelters(shelterResponse.data || []);

    } catch (err) {

      setError(
        err.message || "Unable to load allocation information."
      );

    } finally {

      setLoading(false);

    }

  };


  useEffect(() => {
    loadPage();
  }, []);


  // ----------------------------------------
  // CHANGE DISASTER / AREA FILTER
  // ----------------------------------------

  const handleDisasterChange = async (e) => {

    const disasterId = e.target.value;

    // Changing the disaster resets the area, so allocations of
    // different disasters are never mixed.
    setSelectedDisasterId(disasterId);

    setSelectedAreaId("All");

    setSearch("");

    setStatusFilter("All");

    setError("");

    setNotice("");

    setShowForm(false);

    try {

      setLoading(true);

      await loadAllocations(disasterId, "All");

    } catch (err) {

      setError(
        err.message || "Unable to load allocations for this disaster."
      );

      setAllocations([]);

    } finally {

      setLoading(false);

    }

  };

  // One assigned disaster: open it straight away instead of asking the user to pick.
  useEffect(() => {
    if (isScoped && disasters.length === 1 && !selectedDisasterId) handleDisasterChange({ target: { value: String(disasters[0].disaster_id) } });
  }, [isScoped, disasters, selectedDisasterId]);


  const handleAreaChange = async (e) => {

    const areaId = e.target.value;

    setSelectedAreaId(areaId);

    setError("");

    try {

      setLoading(true);

      await loadAllocations(selectedDisasterId, areaId);

    } catch (err) {

      setError(
        err.message || "Unable to load allocations for this area."
      );

      setAllocations([]);

    } finally {

      setLoading(false);

    }

  };


  // ----------------------------------------
  // REFRESH CURRENT VIEW
  // ----------------------------------------

  const refreshCurrentView = async () => {

    await loadAllocations(selectedDisasterId, selectedAreaId);

  };


  useEffect(() => {
    let active = true;
    const areaIds = [...new Set(
      allocations
        .filter(item =>
          item.is_area_transfer
          && item.allocation_status === "approved"
          && !["assigned", "in_progress", "completed"].includes(
            item.transport_assignment_status
          )
        )
        .map(item => item.area_id)
        .filter(Boolean)
    )];
    if (!areaIds.length) return undefined;

    Promise.all(areaIds.map(async areaId => {
      const response = await apiRequest(
        `/volunteers?location_id=${encodeURIComponent(areaId)}`
      );
      return [areaId, (response.data || []).filter(
        volunteer =>
          volunteer.availability === "available"
          && !volunteer.has_active_assignment
      )];
    })).then(entries => {
      if (active) {
        setTransportVolunteers(previous => ({
          ...previous,
          ...Object.fromEntries(entries)
        }));
      }
    }).catch(err => {
      if (active) {
        setError(err.message || "Unable to load available transport volunteers.");
      }
    });

    return () => { active = false; };
  }, [allocations]);


  // ----------------------------------------
  // FORM INPUT HANDLING
  // ----------------------------------------

  const handleFormChange = (e) => {

    const { name, value } = e.target;

    setFormData(previous => ({

      ...previous,

      [name]: value,

      // Disaster -> area -> destination / resource: changing a step
      // resets the steps below it.
      ...(name === "disaster_id"
        ? {
            area_id: "",
            destination: "",
            resource_id: ""
          }
        : {}),

      ...(name === "area_id"
        ? {
            destination: "",
            resource_id: ""
          }
        : {})

    }));

    if (name === "disaster_id") {
      setResources([]);
    }

    if (name === "area_id") {
      loadFormResources(formData.disaster_id, value);
    }

  };


  // ----------------------------------------
  // OPEN ALLOCATION FORM
  // ----------------------------------------

  const openForm = () => {

    const disasterId =
      selectedDisasterId && selectedDisasterId !== "all"
        ? selectedDisasterId
        : "";

    const areaId =
      disasterId && selectedAreaId !== "All"
        ? selectedAreaId
        : "";

    setFormData({
      ...emptyForm,
      disaster_id: disasterId,
      area_id: areaId
    });

    loadFormResources(disasterId, areaId);

    setError("");

    setNotice("");

    setShowForm(true);

    window.scrollTo({ top: 0, behavior: "smooth" });

  };


  // ----------------------------------------
  // CLOSE FORM
  // ----------------------------------------

  const closeForm = () => {

    setShowForm(false);

    setFormData({ ...emptyForm });

  };


  // ----------------------------------------
  // FORM LISTS: DISASTER -> AREA -> DESTINATION
  // ----------------------------------------

  // Affected areas that belong to the disaster chosen in the form.
  const formAreas = useMemo(() => {

    if (!formData.disaster_id) return [];

    return locations.filter(location =>
      location.location_category !== "operational" &&
      (location.disaster_ids || []).includes(
        Number(formData.disaster_id)
      )
    );

  }, [locations, formData.disaster_id]);


  // Sites inside the chosen area, and the shelters located there.
  const formSites = useMemo(() => {

    if (!formData.area_id) return [];

    return locations.filter(location =>
      String(location.parent_location_id) === formData.area_id
    );

  }, [locations, formData.area_id]);


  const formShelters = useMemo(() => {

    if (!formData.area_id) return [];

    const siteIds = new Set(
      formSites.map(site => site.location_id)
    );

    return shelters.filter(shelter =>
      String(shelter.location_id) === formData.area_id ||
      siteIds.has(shelter.location_id)
    );

  }, [shelters, formSites, formData.area_id]);


  const formResources = resources;


  const selectedResource = formResources.find(resource =>

    String(resource.resource_id) ===
    String(formData.resource_id)

  );


  // ----------------------------------------
  // CREATE ALLOCATION REQUEST
  // ----------------------------------------

  const handleSubmit = async (e) => {

    e.preventDefault();

    setError("");

    setNotice("");


    if (
      !formData.disaster_id ||
      !formData.area_id ||
      !formData.destination ||
      !formData.resource_id
    ) {

      setError(
        "Please select a disaster, affected area, destination and resource."
      );

      return;
    }


    const quantity = Number(formData.quantity_allocated);

    if (!Number.isFinite(quantity) || quantity <= 0) {

      setError("Enter a valid positive allocation quantity.");

      return;
    }


    if (!selectedResource) {

      setError("Please select a valid resource from this area.");

      return;
    }


    if (
      quantity >
      Number(selectedResource.quantity_available)
    ) {

      setError(
        `Only ${selectedResource.quantity_available} ${selectedResource.unit} is currently available.`
      );

      return;
    }


    // Destination is "shelter:<id>" or "loc:<id>".
    const [destinationKind, destinationValue] =
      formData.destination.split(":");

    let destinationLocationId = Number(destinationValue);

    let destinationShelterId = null;

    if (destinationKind === "shelter") {

      const chosenShelter = shelters.find(
        shelter => String(shelter.shelter_id) === destinationValue
      );

      if (!chosenShelter) {

        setError("Please select a valid destination.");

        return;
      }

      destinationShelterId = chosenShelter.shelter_id;

      destinationLocationId = chosenShelter.location_id;

    }


    const payload = {

      resource_id: Number(formData.resource_id),

      disaster_id: Number(formData.disaster_id),

      destination_location_id: destinationLocationId,

      destination_shelter_id: destinationShelterId,

      quantity_allocated: quantity,

      notes: formData.notes.trim() || null

    };


    try {

      setSaving(true);

      const response = await apiRequest(
        "/allocations",
        {
          method: "POST",
          body: JSON.stringify(payload)
        }
      );


      setNotice(
        response.message ||
        "Allocation request created successfully."
      );

      setShowForm(false);

      setFormData({ ...emptyForm });

      await refreshCurrentView();

      // Refresh inventory to reflect any stock changes.
      await loadFormResources("", "");

    } catch (err) {

      setError(
        err.message || "Unable to create allocation request."
      );

    } finally {

      setSaving(false);

    }

  };


  // ----------------------------------------
  // UPDATE ALLOCATION STATUS
  // ----------------------------------------

  const updateStatus = async (allocation, newStatus) => {

    const returningDispatched = (
      newStatus === "cancelled"
      && allocation.allocation_status === "dispatched"
    );
    const confirmed = window.confirm(
      returningDispatched
        ? `Confirm the dispatched stock has physically returned before cancelling allocation A${String(allocation.allocation_id).padStart(3, "0")}?`
        : newStatus === "delivered"
          ? `Verify that allocation A${String(allocation.allocation_id).padStart(3, "0")} was delivered and confirm the inventory update?`
          : `Change allocation A${String(allocation.allocation_id).padStart(3, "0")} to "${displayLabel(newStatus)}"?`
    );

    if (!confirmed) return;


    try {

      setUpdatingId(allocation.allocation_id);

      setError("");

      setNotice("");

      const response = await apiRequest(
        `/allocations/${allocation.allocation_id}`,
        {
          method: "PUT",
          body: JSON.stringify({
            allocation_status: newStatus,
            ...(newStatus === "delivered" ? { delivery_verified: true } : {}),
            ...(returningDispatched ? { return_confirmed: true } : {})
          })
        }
      );


      setNotice(
        response.message || "Allocation status updated."
      );

      await refreshCurrentView();

    } catch (err) {

      setError(
        err.message || "Unable to update allocation."
      );

    } finally {

      setUpdatingId(null);

    }

  };


  const assignTransportVolunteer = async (allocation) => {
    const volunteerId = selectedVolunteer[allocation.allocation_id];
    if (!volunteerId) {
      setError("Select an available volunteer for this transfer.");
      return;
    }

    try {
      setAssigningId(allocation.allocation_id);
      setError("");
      setNotice("");
      const response = await apiRequest("/volunteer-assignments", {
        method: "POST",
        body: JSON.stringify({
          volunteer_id: Number(volunteerId),
          disaster_id: allocation.disaster_id,
          area_id: allocation.area_id,
          assigned_role: "Resource transfer driver",
          allocation_id: allocation.allocation_id,
          delivery_instructions: deliveryInstructions[allocation.allocation_id] || ""
        })
      });
      setNotice(response.message || "Transport task assigned.");
      await refreshCurrentView();
    } catch (err) {
      setError(err.message || "Unable to assign this transport task.");
    } finally {
      setAssigningId(null);
    }
  };


  // ----------------------------------------
  // DELETE PENDING ALLOCATION
  // ----------------------------------------

  const deleteAllocation = async (allocation) => {

    const confirmed = window.confirm(
      "Delete this pending allocation request?"
    );

    if (!confirmed) return;


    try {

      setDeletingId(allocation.allocation_id);

      setError("");

      setNotice("");

      const response = await apiRequest(
        `/allocations/${allocation.allocation_id}`,
        {
          method: "DELETE"
        }
      );


      setNotice(
        response.message || "Allocation deleted successfully."
      );

      await refreshCurrentView();

    } catch (err) {

      setError(
        err.message || "Unable to delete allocation."
      );

    } finally {

      setDeletingId(null);

    }

  };


  // ----------------------------------------
  // AVAILABLE ACTIONS FOR EACH STATUS
  // ----------------------------------------

  const renderActions = (allocation) => {

    const busy =
      updatingId === allocation.allocation_id ||
      deletingId === allocation.allocation_id ||
      assigningId === allocation.allocation_id;

    if (busy) {

      return (
        <span className="allocation-muted">
          Updating...
        </span>
      );

    }

    const buttons = [];

    if (allocation.allocation_status === "pending") {

      buttons.push(
        <button
          key="approve"
          type="button"
          className="allocation-action approve"
          onClick={() => updateStatus(allocation, "approved")}
        >
          Approve
        </button>
      );

      buttons.push(
        <button
          key="cancel"
          type="button"
          className="allocation-action cancel"
          onClick={() => updateStatus(allocation, "cancelled")}
        >
          Cancel
        </button>
      );

      buttons.push(
        <button
          key="delete"
          type="button"
          className="allocation-action delete"
          onClick={() => deleteAllocation(allocation)}
        >
          Delete
        </button>
      );

    }


    if (allocation.allocation_status === "approved") {

      buttons.push(
        <button
          key="dispatch"
          type="button"
          className="allocation-action dispatch"
          disabled={
            allocation.is_area_transfer
            && !["assigned", "in_progress"].includes(
              allocation.transport_assignment_status
            )
          }
          onClick={() => updateStatus(allocation, "dispatched")}
        >
          Mark Dispatched
        </button>
      );

      if (allocation.is_area_transfer) {
        const assignedStatus = allocation.transport_assignment_status;
        const volunteers = transportVolunteers[allocation.area_id] || [];
        if (["assigned", "in_progress", "completed"].includes(assignedStatus)) {
          buttons.push(
            <span key="transport-status" className="allocation-transport-status">
              Transport: {displayLabel(assignedStatus)}
              {allocation.transport_volunteer_name
                ? ` · ${allocation.transport_volunteer_name}`
                : ""}
            </span>
          );
        } else {
          buttons.push(
            <div key="transport-form" className="allocation-transport-form">
              <label>
                Available transport volunteer
                <select
                  value={selectedVolunteer[allocation.allocation_id] || ""}
                  onChange={event => setSelectedVolunteer(previous => ({
                    ...previous,
                    [allocation.allocation_id]: event.target.value
                  }))}
                  disabled={assigningId === allocation.allocation_id}
                >
                  <option value="">Select a volunteer</option>
                  {volunteers.map(volunteer => (
                    <option key={volunteer.volunteer_id} value={volunteer.volunteer_id}>
                      {volunteer.full_name}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Delivery instructions
                <textarea
                  rows="2"
                  maxLength="1000"
                  value={deliveryInstructions[allocation.allocation_id] || ""}
                  onChange={event => setDeliveryInstructions(previous => ({
                    ...previous,
                    [allocation.allocation_id]: event.target.value
                  }))}
                  disabled={assigningId === allocation.allocation_id}
                />
              </label>
              <button
                type="button"
                className="allocation-action approve"
                disabled={
                  assigningId === allocation.allocation_id
                  || volunteers.length === 0
                }
                onClick={() => assignTransportVolunteer(allocation)}
              >
                {assigningId === allocation.allocation_id
                  ? "Assigning…"
                  : "Assign volunteer"}
              </button>
              {volunteers.length === 0 && (
                <span className="allocation-muted">
                  No available volunteers are listed for this destination area.
                </span>
              )}
            </div>
          );
        }
      }

      buttons.push(
        <button
          key="cancel"
          type="button"
          className="allocation-action cancel"
          onClick={() => updateStatus(allocation, "cancelled")}
        >
          Cancel
        </button>
      );

    }


    if (allocation.allocation_status === "dispatched") {

      buttons.push(
        <button
          key="delivered"
          type="button"
          className="allocation-action delivered"
          onClick={() => updateStatus(allocation, "delivered")}
        >
          Verify Delivery
        </button>
      );
      if (allocation.is_area_transfer) {
        buttons.push(
          <span key="transport-status" className="allocation-transport-status">
            Transport: {displayLabel(allocation.transport_assignment_status || "unknown")}
            {allocation.transport_volunteer_name
              ? ` · ${allocation.transport_volunteer_name}`
              : ""}
          </span>
        );
        buttons.push(
          <button
            key="return-cancel"
            type="button"
            className="allocation-action cancel"
            onClick={() => updateStatus(allocation, "cancelled")}
          >
            Cancel after return
          </button>
        );
      }

    }

    return (

      <div className="allocation-actions">

        {buttons.length
          ? buttons
          : <span className="allocation-muted">No actions</span>}

      </div>

    );

  };


  // ----------------------------------------
  // ALLOCATIONS FOR THE CURRENT SELECTION
  // ----------------------------------------

  // The server already filtered by disaster and area.
  const scopedAllocations = allocations;


  // ----------------------------------------
  // SEARCH AND STATUS FILTER
  // ----------------------------------------

  const filteredAllocations = scopedAllocations.filter(allocation => {

    const searchText = search.toLowerCase().trim();

    const searchableValues = [
      allocation.allocation_id,
      allocation.resource_name,
      allocation.disaster_type,
      allocation.location_name,
      allocation.area_name,
      allocation.destination_name,
      allocation.destination_shelter_name,
      allocation.district,
      allocation.state,
      allocation.allocated_by_name,
      allocation.notes
    ];

    const matchesSearch = searchableValues.some(value =>

      String(value || "")
        .toLowerCase()
        .includes(searchText)

    );

    const matchesStatus =
      statusFilter === "All" ||
      allocation.allocation_status === statusFilter;

    return matchesSearch && matchesStatus;

  });


  // ----------------------------------------
  // STATISTICS
  // ----------------------------------------

  const totalAllocations = scopedAllocations.length;

  const pendingCount = scopedAllocations.filter(
    item => item.allocation_status === "pending"
  ).length;

  const approvedCount = scopedAllocations.filter(
    item => item.allocation_status === "approved"
  ).length;

  const dispatchedCount = scopedAllocations.filter(
    item => item.allocation_status === "dispatched"
  ).length;

  const deliveredCount = scopedAllocations.filter(
    item => item.allocation_status === "delivered"
  ).length;


  // ----------------------------------------
  // TABLE DATA
  // ----------------------------------------

  const tableData = filteredAllocations.map(allocation => ({

    allocationId: allocation.allocation_id,

    id: `A${String(allocation.allocation_id).padStart(3, "0")}`,

    resource: allocation.resource_name,

    disaster: allocation.disaster_type,

    location: allocation.area_name || allocation.location_name || "—",

    destination: allocation.destination_shelter_name
      ? `Shelter: ${allocation.destination_shelter_name}`
      : allocation.destination_name
        ? `${allocation.destination_name} (${allocation.destination_type})`
        : "Not specified",

    quantity: `${allocation.quantity_allocated} ${allocation.unit}`,

    status: allocation.is_area_transfer
      && allocation.allocation_status === "approved"
      && ["assigned", "in_progress"].includes(allocation.transport_assignment_status)
      ? "Assigned"
      : allocation.allocation_status === "pending"
        ? "Pending approval"
        : displayLabel(allocation.allocation_status),
    transport: allocation.transport_assignment_status
      ? `${displayLabel(allocation.transport_assignment_status)}${allocation.transport_volunteer_name
        ? ` · ${allocation.transport_volunteer_name}`
        : ""}`
      : allocation.is_area_transfer ? "Not assigned" : "—",

    requestedBy: allocation.allocated_by_name || "—",

    requestedAt: formatDate(allocation.allocated_at),

    dispatchedAt: formatDate(allocation.dispatched_at),

    original: allocation

  }));


  // ----------------------------------------
  // TABLE COLUMNS
  // ----------------------------------------

  const columns = [

    {
      key: "id",
      label: "Allocation ID"
    },

    {
      key: "resource",
      label: "Resource"
    },

    {
      key: "disaster",
      label: "Disaster"
    },

    {
      key: "location",
      label: "Affected Area"
    },

    {
      key: "destination",
      label: "Destination"
    },

    {
      key: "quantity",
      label: "Allocated Quantity"
    },

    {
      key: "status",
      label: "Status",
      render: row => (
        <StatusBadge
          status={row.status}
        />
      )
    },

    {
      key: "transport",
      label: "Transport task"
    },

    {
      key: "requestedBy",
      label: "Requested By"
    },

    {
      key: "requestedAt",
      label: "Requested At"
    },

    {
      key: "dispatchedAt",
      label: "Dispatched At"
    },

    {
      key: "actions",
      label: "Actions",
      render: row => renderActions(row.original)
    }

  ];


  // ----------------------------------------
  // AREAS OF THE SELECTED DISASTER (for the filter)
  // ----------------------------------------

  const filterAreas = selectedDisasterId
    ? locations.filter(location =>
        location.location_category !== "operational" &&
        (
          selectedDisasterId === "all" ||
          (location.disaster_ids || []).includes(
            Number(selectedDisasterId)
          )
        )
      )
    : [];

  const selectedDisaster = disasters.find(
    disaster => String(disaster.disaster_id) === selectedDisasterId
  );

  const selectedArea = filterAreas.find(
    area => String(area.location_id) === selectedAreaId
  );

  const locationViewReady = selectedDisasterId !== "";


  // ----------------------------------------
  // ACCESS CONTROL MESSAGE
  // ----------------------------------------

  if (!canManage) {

    return (

      <div className="module-page">

        <PageHeader
          title="Resource Allocation"
          description="Manage the allocation and delivery of relief resources."
        />

        <SectionCard title="Access Restricted">

          <p>
            Resource Allocation is available to administrators,
            coordinators and NGO operators.
          </p>

        </SectionCard>

      </div>

    );

  }


  // ----------------------------------------
  // PAGE UI
  // ----------------------------------------

  return (

    <div className="module-page allocations-page">

      <PageHeader

        title="Resource Allocation"

        description="Allocate relief supplies to disasters and track their delivery."

        action={

          <button
            type="button"
            className="module-primary-button"
            onClick={openForm}
          >
            + New Allocation
          </button>

        }

      />


      {notice && (
        <div className="allocation-notice">
          {notice}
        </div>
      )}


      {error && (
        <div className="allocation-error">
          {error}
        </div>
      )}


      {/* DISASTER AND AREA SELECTOR */}

      <SectionCard title="Select Disaster and Affected Area">

        <div className="allocation-location-filter">

          <label htmlFor="allocation-disaster">
            1. Disaster
          </label>

          {isScoped && disasters.length === 1 ? (<span style={{ display: "block", padding: "10px 12px", background: "#eef5f1", border: "1px solid #cfe0d8", borderRadius: 3, color: "#183746", fontSize: 14 }}><strong>Your assigned disaster:</strong> {disasterLabel(disasters[0])}</span>) : (<select
            id="allocation-disaster"
            value={selectedDisasterId}
            onChange={handleDisasterChange}
          >

            <option value="">
              Select a disaster
            </option>

            {!isCoordinator && (

              <option value="all">
                All disasters (overview)
              </option>

            )}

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

              <label htmlFor="allocation-area">
                2. Affected area
              </label>

              <select
                id="allocation-area"
                value={selectedAreaId}
                onChange={handleAreaChange}
              >

                <option value="All">
                  All affected areas of this disaster
                </option>

                {filterAreas.map(area => (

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

        </div>

      </SectionCard>


      {!locationViewReady && (

        <div className="allocation-empty">

          <h3>Select a disaster</h3>

          <p>
            Choose a disaster above to view and manage its resource
            allocations, or start a new allocation with the button above.
          </p>

        </div>

      )}


      {/* MAIN CONTENT */}

      {locationViewReady && (

        <>

          <div className="allocation-current-location">

            <span>
              {selectedAreaId === "All"
                ? "Showing combined allocation information"
                : "Currently monitoring"}
            </span>

            <strong>
              {selectedAreaId === "All"
                ? selectedDisaster
                  ? `All areas of ${disasterLabel(selectedDisaster)}`
                  : "All disasters"
                : selectedArea?.location_name || "Selected Area"}
            </strong>

          </div>


          {/* STATISTICS */}

          <StatGrid>

            <StatCard
              label="Total Allocations"
              value={totalAllocations}
              note="All allocation records"
            />

            <StatCard
              label="Pending"
              value={pendingCount}
              note="Awaiting approval"
            />

            <StatCard
              label="Approved"
              value={approvedCount}
              note="Ready for dispatch"
            />

            <StatCard
              label="Dispatched"
              value={dispatchedCount}
              note={`${deliveredCount} delivered`}
            />

          </StatGrid>


          {/* CREATE ALLOCATION FORM */}

          {showForm && (

            <SectionCard title="Create Allocation Request">

              <form
                className="module-form allocation-form"
                onSubmit={handleSubmit}
              >

                <label>
                  Disaster *

                  <select
                    name="disaster_id"
                    value={formData.disaster_id}
                    onChange={handleFormChange}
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
                    onChange={handleFormChange}
                    required
                    disabled={!formData.disaster_id}
                  >

                    <option value="">
                      {formData.disaster_id
                        ? "Select Affected Area"
                        : "Select a disaster first"}
                    </option>

                    {formAreas.map(area => (

                      <option
                        key={area.location_id}
                        value={String(area.location_id)}
                      >
                        {area.location_name}, {area.district}
                      </option>

                    ))}

                  </select>

                  {formData.disaster_id && formAreas.length === 0 && (

                    <small className="allocation-hint">
                      No affected areas are linked to this disaster.
                    </small>

                  )}

                </label>


                <label>
                  Destination *

                  <select
                    name="destination"
                    value={formData.destination}
                    onChange={handleFormChange}
                    required
                    disabled={!formData.area_id}
                  >

                    <option value="">
                      {formData.area_id
                        ? "Select Destination"
                        : "Select an affected area first"}
                    </option>

                    {formShelters.length > 0 && (

                      <optgroup label="Shelters">

                        {formShelters.map(shelter => (

                          <option
                            key={`shelter-${shelter.shelter_id}`}
                            value={`shelter:${shelter.shelter_id}`}
                          >
                            {shelter.shelter_name}
                          </option>

                        ))}

                      </optgroup>

                    )}

                    {[
                      ["Relief Camp Site", "Relief camps"],
                      ["Shelter", "Shelter sites"],
                      ["Distribution Point", "Distribution points"]
                    ].map(([type, label]) => {

                      const sites = formSites.filter(
                        site => site.location_type === type
                      );

                      return sites.length > 0 && (

                        <optgroup key={type} label={label}>

                          {sites.map(site => (

                            <option
                              key={site.location_id}
                              value={`loc:${site.location_id}`}
                            >
                              {site.location_name}
                            </option>

                          ))}

                        </optgroup>

                      );

                    })}

                  </select>

                  {formData.area_id &&
                    formShelters.length === 0 &&
                    !formSites.some(site =>
                      ["Relief Camp Site", "Shelter", "Distribution Point"]
                        .includes(site.location_type)
                    ) && (

                    <small className="allocation-hint">
                      This area has no shelter, relief camp or
                      distribution point yet. Add one first.
                    </small>

                  )}

                </label>


                <label>
                  Resource *

                  <select
                    name="resource_id"
                    value={formData.resource_id}
                    onChange={handleFormChange}
                    required
                    disabled={!formData.area_id}
                  >

                    <option value="">
                      Select Resource
                    </option>

                    {formResources.map(resource => (

                      <option
                        key={resource.resource_id}
                        value={resource.resource_id}
                      >
                        {resource.resource_name} — {resource.quantity_available} {resource.unit} available
                      </option>

                    ))}

                  </select>

                  {formData.area_id && formResources.length === 0 && (

                    <small className="allocation-hint">
                      No resources are registered for this disaster and affected area.
                    </small>

                  )}

                </label>


                <label>
                  Quantity to Allocate *

                  <input
                    type="number"
                    name="quantity_allocated"
                    value={formData.quantity_allocated}
                    onChange={handleFormChange}
                    min="0.01"
                    max={selectedResource?.quantity_available}
                    step="0.01"
                    placeholder="Enter quantity"
                    required
                  />

                </label>


                {selectedResource && (

                  <div className="allocation-stock-info">

                    <span>Current available stock</span>

                    <strong>
                      {selectedResource.quantity_available} {selectedResource.unit}
                    </strong>

                  </div>

                )}


                <label className="allocation-full-width">
                  Notes

                  <textarea
                    name="notes"
                    value={formData.notes}
                    onChange={handleFormChange}
                    placeholder="Reason for allocation or special instructions..."
                    rows="3"
                  />

                </label>


                <div className="allocation-form-actions allocation-full-width">

                  <button
                    type="submit"
                    className="module-primary-button"
                    disabled={
                      saving ||
                      !formAreas.length ||
                      !formResources.length
                    }
                  >
                    {saving
                      ? "Submitting..."
                      : "Create Allocation Request"}
                  </button>


                  <button
                    type="button"
                    className="allocation-cancel-button"
                    onClick={closeForm}
                    disabled={saving}
                  >
                    Cancel
                  </button>

                </div>

              </form>

            </SectionCard>

          )}


          {/* ALLOCATION RECORDS */}

          <SectionCard title="Allocation Records">

            <SearchFilters>

              <input
                type="search"
                placeholder="Search resource, disaster or location..."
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

                {allocationStatuses.map(status => (

                  <option
                    key={status}
                    value={status}
                  >
                    {displayLabel(status)}
                  </option>

                ))}

              </select>

            </SearchFilters>


            {loading ? (

              <p className="module-muted">
                Loading allocations...
              </p>

            ) : (

              <DataTable
                columns={columns}
                data={tableData}
                rowKey="allocationId"
                emptyMessage="No allocation records found for this selection."
              />

            )}

          </SectionCard>

        </>

      )}

    </div>

  );

}


export default Allocations;