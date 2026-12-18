import { useCallback, useEffect, useMemo, useState } from "react";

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
import "./Resources.css";


const emptyResource = {
  location_id: "",
  resource_name: "",
  category: "Food",
  quantity_available: "",
  unit: "",
  minimum_stock: "0"
};


const resourceCategories = [
  "Food",
  "Water",
  "Medicine",
  "Clothing",
  "Rescue Equipment",
  "Other"
];


function formatNumber(value) {
  return Number(value || 0).toLocaleString("en-IN");
}


function Resources() {

  const { user } = useAuth();

  const role = user?.role?.toLowerCase();

  const isAdmin = role === "admin";
  const isVolunteer = role === "volunteer";
  const isScoped = ["coordinator", "ngo"].includes(role);

  const canManage = [
    "admin",
    "coordinator",
    "ngo"
  ].includes(role);


  // -----------------------------------------
  // DATA
  // -----------------------------------------

  const [resources, setResources] = useState([]);
  const [disasters, setDisasters] = useState([]);
  const [locations, setLocations] = useState([]);
  const [locationSummary, setLocationSummary] = useState([]);
  const [assignedLocation, setAssignedLocation] = useState(null);


  // -----------------------------------------
  // DISASTER FILTER
  // -----------------------------------------

  const [selectedDisasterId, setSelectedDisasterId] = useState("");


  // -----------------------------------------
  // SEARCH AND STOCK FILTER
  // -----------------------------------------

  const [search, setSearch] = useState("");
  const [stockFilter, setStockFilter] = useState("All");


  // -----------------------------------------
  // FORM STATE
  // -----------------------------------------

  const [showForm, setShowForm] = useState(false);
  const [editingId, setEditingId] = useState(null);
  const [resourceForm, setResourceForm] = useState(emptyResource);


  // -----------------------------------------
  // REQUEST STATE
  // -----------------------------------------

  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [deletingId, setDeletingId] = useState(null);

  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");


  // -----------------------------------------
  // LOAD INVENTORY FOR SELECTED DISASTER
  // -----------------------------------------

  const loadInventory = async (disasterId = null) => {

    let endpoint = "/resources";

    if (disasterId) {
      endpoint += `?disaster_id=${encodeURIComponent(disasterId)}`;
    }

    const response = await apiRequest(endpoint);

    setResources(response.data || []);

    setLocationSummary(response.location_summary || []);

    return response;
  };


  // -----------------------------------------
  // INITIAL PAGE LOAD
  // -----------------------------------------

  const loadPage = useCallback(async () => {

    try {

      if (isVolunteer) {

        const response = await apiRequest("/resources");

        setResources(response.data || []);

        setLocationSummary(
          response.location_summary || []
        );

        const scope = response.scope || {};

        setAssignedLocation(
          scope.assigned_location || null
        );

        setLocations([]);

      } else {

        const disasterResponse = await apiRequest("/disasters");
        const availableDisasters = disasterResponse.data || [];

        setDisasters(availableDisasters);
        setLocations([]);
        setResources([]);
        setLocationSummary([]);
        setSelectedDisasterId(
          isScoped && availableDisasters.length === 1
            ? String(availableDisasters[0].disaster_id)
            : ""
        );

      }

    } catch (err) {

      setError(
        err.message || "Unable to load resource information."
      );

    } finally {

      setLoading(false);

    }

  }, [isScoped, isVolunteer]);


  useEffect(() => {
    let active = true;

    Promise.resolve().then(() => {
      if (active) loadPage();
    });

    return () => {
      active = false;
    };
  }, [loadPage]);


  // -----------------------------------------
  // CHANGE DISASTER
  // -----------------------------------------

  const handleDisasterSelect = (e) => {

    const disasterId = e.target.value;

    setSelectedDisasterId(disasterId);
    setLocations([]);
    setResources([]);
    setLocationSummary([]);
    setLoading(Boolean(disasterId));

    setError("");
    setNotice("");

    setSearch("");
    setStockFilter("All");
    setShowForm(false);
    setResourceForm({ ...emptyResource });

  };


  useEffect(() => {
    if (!selectedDisasterId) {
      return;
    }

    let cancelled = false;

    const loadDisasterInventory = async () => {
      try {
        setLoading(true);
        setError("");

        const [locationResponse, inventoryResponse] = await Promise.all([
          apiRequest(
            `/locations?disaster_id=${encodeURIComponent(selectedDisasterId)}`
          ),
          apiRequest(
            `/resources?disaster_id=${encodeURIComponent(selectedDisasterId)}`
          )
        ]);

        if (cancelled) return;

        setLocations(locationResponse.data || []);
        setResources(inventoryResponse.data || []);
        setLocationSummary(inventoryResponse.location_summary || []);
      } catch (err) {
        if (cancelled) return;

        setError(
          err.message || "Unable to load inventory for this disaster."
        );
        setLocations([]);
        setResources([]);
        setLocationSummary([]);
      } finally {
        if (!cancelled) setLoading(false);
      }
    };

    loadDisasterInventory();

    return () => {
      cancelled = true;
    };
  }, [selectedDisasterId]);


  // -----------------------------------------
  // The API returns inventory and summaries for the selected disaster.
  // -----------------------------------------

  const locationScopedResources = useMemo(() => {
    return resources;
  }, [resources]);


  // -----------------------------------------
  // LOCATION SUMMARY FILTER
  // -----------------------------------------

  const locationScopedSummary = useMemo(() => {
    return locationSummary;
  }, [locationSummary]);


  // -----------------------------------------
  // HANDLE RESOURCE INPUTS
  // -----------------------------------------

  const handleResourceChange = (e) => {

    const { name, value } = e.target;

    setResourceForm(previous => ({
      ...previous,
      [name]: value
    }));

  };


  // -----------------------------------------
  // OPEN ADD RESOURCE FORM
  // -----------------------------------------

  const handleAddResource = () => {

    const defaultLocation = locations.length
      ? String(locations[0].location_id)
      : "";

    setEditingId(null);

    setResourceForm({
      ...emptyResource,
      location_id: defaultLocation
    });

    setError("");
    setNotice("");

    setShowForm(true);

  };


  // -----------------------------------------
  // OPEN EDIT RESOURCE FORM
  // -----------------------------------------

  const handleEditResource = (resource) => {

    setEditingId(resource.resource_id);

    setResourceForm({

      location_id: String(resource.location_id),
      resource_name: resource.resource_name || "",
      category: resource.category || "Other",
      quantity_available: String(resource.quantity_available),
      unit: resource.unit || "",
      minimum_stock: String(resource.minimum_stock ?? 0)

    });

    setError("");
    setNotice("");

    setShowForm(true);

  };


  // -----------------------------------------
  // CLOSE FORM
  // -----------------------------------------

  const closeForm = () => {

    setShowForm(false);

    setEditingId(null);

    setResourceForm({ ...emptyResource });

    setError("");

  };


  // -----------------------------------------
  // ADD / UPDATE RESOURCE
  // -----------------------------------------

  const handleResourceSubmit = async (e) => {

    e.preventDefault();

    setError("");
    setNotice("");

    if (!resourceForm.location_id) {

      setError("Please select a location.");

      return;
    }

    const quantity = Number(
      resourceForm.quantity_available
    );

    const minimumStock = Number(
      resourceForm.minimum_stock
    );

    if (!Number.isFinite(quantity) || quantity < 0) {

      setError("Enter a valid available quantity.");

      return;
    }

    if (!Number.isFinite(minimumStock) || minimumStock < 0) {

      setError("Enter a valid minimum stock level.");

      return;
    }

    const payload = {

      ...resourceForm,

      location_id: Number(resourceForm.location_id),

      disaster_id: Number(selectedDisasterId),

      quantity_available: quantity,

      minimum_stock: minimumStock

    };

    try {

      setSaving(true);

      const isEditing = editingId !== null;

      const response = await apiRequest(
        isEditing
          ? `/resources/${editingId}`
          : "/resources",
        {
          method: isEditing ? "PUT" : "POST",
          body: JSON.stringify(payload)
        }
      );

      setNotice(
        response.message ||
        (
          isEditing
            ? "Resource updated successfully."
            : "Resource added successfully."
        )
      );

      setShowForm(false);
      setEditingId(null);

      setResourceForm({ ...emptyResource });

      await loadInventory(selectedDisasterId);

    } catch (err) {

      setError(
        err.message || "Unable to save resource."
      );

    } finally {

      setSaving(false);

    }

  };


  // -----------------------------------------
  // DELETE RESOURCE
  // -----------------------------------------

  const handleDeleteResource = async (resource) => {

    const confirmed = window.confirm(
      `Delete "${resource.resource_name}" from ${resource.location_name} inventory?\n\nResources with allocation records cannot be deleted.`
    );

    if (!confirmed) return;

    try {

      setDeletingId(resource.resource_id);

      setError("");
      setNotice("");

      const response = await apiRequest(
        `/resources/${resource.resource_id}`,
        {
          method: "DELETE"
        }
      );

      setNotice(
        response.message || "Resource deleted successfully."
      );

      await loadInventory(selectedDisasterId);

    } catch (err) {

      setError(
        err.message || "Unable to delete resource."
      );

    } finally {

      setDeletingId(null);

    }

  };


  // -----------------------------------------
  // SEARCH AND STOCK FILTER
  // -----------------------------------------

  const filteredResources = locationScopedResources.filter(resource => {

    const searchText = search.toLowerCase().trim();

    const searchableValues = [
      resource.resource_id,
      resource.resource_name,
      resource.category,
      resource.location_name,
      resource.district,
      resource.state
    ];

    const matchesSearch = searchableValues.some(value =>

      String(value || "")
        .toLowerCase()
        .includes(searchText)

    );

    const matchesStock =
      stockFilter === "All" ||
      resource.stock_status === stockFilter;

    return matchesSearch && matchesStock;

  });


  // -----------------------------------------
  // LOCATION-SPECIFIC STATISTICS
  // -----------------------------------------

  const totalItems = locationScopedResources.length;

  const lowStock = locationScopedResources.filter(
    resource => resource.stock_status === "low_stock"
  ).length;

  const outOfStock = locationScopedResources.filter(
    resource => resource.stock_status === "out_of_stock"
  ).length;

  const availableItems = locationScopedResources.filter(
    resource => resource.stock_status === "available"
  ).length;

  const totalCategories = new Set(
    locationScopedResources.map(resource => resource.category)
  ).size;


  // -----------------------------------------
  // SELECTED DISASTER DETAILS
  // -----------------------------------------

  const selectedDisaster = disasters.find(
    disaster =>
      String(disaster.disaster_id) === String(selectedDisasterId)
  ) || null;

  const locationViewReady = isVolunteer || Boolean(selectedDisasterId);


  // -----------------------------------------
  // LOCATION SUMMARY TABLE
  // -----------------------------------------

  const overviewRows = locationScopedSummary.map(location => ({

    locationId: location.location_id,
    name: location.location_name,
    district: location.district,
    state: location.state,
    totalItems: location.total_items,
    lowStock: location.low_stock_items,
    outOfStock: location.out_of_stock_items,
    available: location.available_items,
    categories: location.total_categories

  }));


  const overviewColumns = [

    { key: "name", label: "Location" },
    { key: "district", label: "District" },
    { key: "state", label: "State" },
    { key: "totalItems", label: "Resource Items" },
    { key: "categories", label: "Categories" },
    { key: "available", label: "Available" },
    { key: "lowStock", label: "Low Stock" },
    { key: "outOfStock", label: "Out of Stock" }

  ];


  // -----------------------------------------
  // RESOURCE TABLE DATA
  // -----------------------------------------

  const resourceRows = filteredResources.map(resource => ({

    resourceId: resource.resource_id,

    id: `R${String(resource.resource_id).padStart(3, "0")}`,

    name: resource.resource_name,

    category: resource.category,

    location: resource.location_name || "Unknown",

    quantity: Number(resource.quantity_available),

    unit: resource.unit,

    minimum: Number(resource.minimum_stock),

    stock: resource.stock_status,

    original: resource

  }));


  // -----------------------------------------
  // RESOURCE TABLE COLUMNS
  // -----------------------------------------

  const resourceColumns = [

    { key: "id", label: "Resource ID" },

    { key: "name", label: "Resource Name" },

    { key: "category", label: "Category" },

    ...(
      isVolunteer
        ? []
        : [
            {
              key: "location",
              label: "Location"
            }
          ]
    ),

    {
      key: "quantity",
      label: "Available",
      render: row => `${row.quantity} ${row.unit}`
    },

    {
      key: "minimum",
      label: "Minimum Stock",
      render: row => `${row.minimum} ${row.unit}`
    },

    {
      key: "stock",
      label: "Stock Status",
      render: row => (
        <StatusBadge status={row.stock.replaceAll("_", " ")} />
      )
    },

    ...(
      canManage
        ? [
            {
              key: "actions",
              label: "Actions",
              render: row => (
                <div className="resource-actions">

                  <button
                    type="button"
                    className="resource-edit-button"
                    onClick={() => handleEditResource(row.original)}
                  >
                    Edit
                  </button>

                  <button
                    type="button"
                    className="resource-delete-button"
                    onClick={() => handleDeleteResource(row.original)}
                    disabled={deletingId === row.resourceId}
                  >
                    {deletingId === row.resourceId
                      ? "Deleting..."
                      : "Delete"}
                  </button>

                </div>
              )
            }
          ]
        : []
    )

  ];


  // -----------------------------------------
  // PAGE UI
  // -----------------------------------------

  return (

    <div className="module-page resources-page">

      <PageHeader
        title="Resource Management"
        description="Manage relief supplies and monitor inventory by disaster and affected area."
        action={
          canManage && locationViewReady && locations.length > 0 && (
            <button
              type="button"
              className="module-primary-button"
              onClick={handleAddResource}
            >
              + Add Resource
            </button>
          )
        }
      />


      {notice && (
        <p className="resource-notice">{notice}</p>
      )}

      {error && (
        <p className="resource-error">{error}</p>
      )}


      {/* VOLUNTEER LOCATION */}

      {isVolunteer && (

        <div className="resource-location-banner">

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

          <span className="resource-scope-label">
            Location-specific inventory
          </span>

        </div>

      )}


      {/* DISASTER SELECTOR */}

      {!isVolunteer && (

        <SectionCard title="Select Disaster">

          <div className="resource-location-filter">

            <label htmlFor="resource-disaster-filter">
              View inventory for disaster
            </label>

            <select
              id="resource-disaster-filter"
              value={selectedDisasterId}
              onChange={handleDisasterSelect}
            >

              <option value="">
                Select a disaster
              </option>

              {disasters.map(disaster => (

                <option
                  key={disaster.disaster_id}
                  value={String(disaster.disaster_id)}
                >
                  #{disaster.disaster_id} · {disaster.disaster_type} — {disaster.location_name || disaster.status}
                </option>

              ))}

            </select>

            {isScoped && (
              <p>
                Only disasters assigned to your account are available here.
              </p>
            )}

          </div>

        </SectionCard>

      )}


      {/* LOADING */}

      {loading ? (

        <SectionCard title="Resource Inventory">
          <p className="module-muted">
            Loading resource information...
          </p>
        </SectionCard>

      ) : (

        <>

          {isVolunteer && !assignedLocation && (

            <div className="resource-empty-location">

              <h3>Volunteer location not linked</h3>

              <p>
                Your volunteer profile is not connected to a registered
                location. Please ask an administrator or coordinator
                to update your volunteer profile.
              </p>

            </div>

          )}


          {isScoped && disasters.length === 0 && (

            <div className="resource-empty-location">

              <h3>No disaster assigned</h3>

              <p>
                Ask an administrator to assign a disaster to your account
                before accessing its resource inventory.
              </p>

            </div>

          )}

          {!isVolunteer && !isScoped && !selectedDisasterId && (
            <div className="resource-empty-location">
              <h3>Select a disaster</h3>
              <p>Choose a disaster above to view its affected-area inventory.</p>
            </div>
          )}


          {locationViewReady &&
            (!isVolunteer || assignedLocation) && (

            <>

              {/* CURRENT LOCATION */}

              <div className="resource-current-location">

                <span>
                  {isVolunteer ? "Currently monitoring" : "Selected disaster"}
                </span>

                <strong>
                  {isVolunteer
                    ? assignedLocation?.location_name || "Selected Location"
                    : selectedDisaster
                      ? `#${selectedDisaster.disaster_id} · ${selectedDisaster.disaster_type}`
                      : "Selected Disaster"}
                </strong>

                {(isVolunteer ? assignedLocation : selectedDisaster) && (
                  <small>
                    {isVolunteer
                      ? [
                          assignedLocation.district,
                          assignedLocation.state
                        ].filter(Boolean).join(", ")
                      : selectedDisaster.location_name}
                  </small>
                )}

              </div>


              {/* LOCATION-SPECIFIC STATISTICS */}

              <StatGrid>

                <StatCard
                  label="Total Resource Items"
                  value={formatNumber(totalItems)}
                  note="In selected inventory"
                />

                <StatCard
                  label="Available Items"
                  value={formatNumber(availableItems)}
                  note="Above minimum stock"
                />

                <StatCard
                  label="Low Stock Items"
                  value={formatNumber(lowStock)}
                  note="At or below minimum stock"
                />

                <StatCard
                  label="Out of Stock"
                  value={formatNumber(outOfStock)}
                  note={`${totalCategories} resource categories`}
                />

              </StatGrid>


              {/* ADMIN LOCATION OVERVIEW */}

              {isAdmin && selectedDisasterId && (

                <SectionCard title="Inventory Overview by Affected Area">

                  <p className="resource-section-description">
                    Compare resource stock levels across the affected areas
                    linked to this disaster.
                  </p>

                  <DataTable
                    columns={overviewColumns}
                    data={overviewRows}
                    rowKey="locationId"
                    emptyMessage="No registered locations found."
                  />

                </SectionCard>

              )}


              {/* ADD / EDIT RESOURCE FORM */}

              {showForm && canManage && (

                <SectionCard
                  title={
                    editingId
                      ? "Edit Resource"
                      : "Add New Resource"
                  }
                >

                  <form
                    className="module-form resource-form"
                    onSubmit={handleResourceSubmit}
                  >

                    <label>
                      Resource Name *

                      <input
                        type="text"
                        name="resource_name"
                        value={resourceForm.resource_name}
                        onChange={handleResourceChange}
                        placeholder="Example: Drinking Water"
                        maxLength="120"
                        required
                      />
                    </label>


                    <label>
                      Category *

                      <select
                        name="category"
                        value={resourceForm.category}
                        onChange={handleResourceChange}
                        required
                      >
                        {resourceCategories.map(category => (
                          <option key={category} value={category}>
                            {category}
                          </option>
                        ))}
                      </select>
                    </label>


                    <label>
                      Affected Area *

                      <select
                        name="location_id"
                        value={resourceForm.location_id}
                        onChange={handleResourceChange}
                        required
                      >
                        <option value="">
                          Select affected area
                        </option>

                        {locations.map(location => (
                          <option
                            key={location.location_id}
                            value={location.location_id}
                          >
                            {location.location_name}, {location.district}
                          </option>
                        ))}
                      </select>
                    </label>


                    <label>
                      Available Quantity *

                      <input
                        type="number"
                        name="quantity_available"
                        value={resourceForm.quantity_available}
                        onChange={handleResourceChange}
                        min="0"
                        step="0.01"
                        required
                      />
                    </label>


                    <label>
                      Unit *

                      <input
                        type="text"
                        name="unit"
                        value={resourceForm.unit}
                        onChange={handleResourceChange}
                        placeholder="kg, litres, packets, units"
                        maxLength="30"
                        required
                      />
                    </label>


                    <label>
                      Minimum Stock Level

                      <input
                        type="number"
                        name="minimum_stock"
                        value={resourceForm.minimum_stock}
                        onChange={handleResourceChange}
                        min="0"
                        step="0.01"
                      />
                    </label>


                    <div className="full-width resource-form-actions">

                      <button
                        type="submit"
                        className="module-primary-button"
                        disabled={saving}
                      >
                        {saving
                          ? "Saving..."
                          : editingId
                            ? "Update Resource"
                            : "Save Resource"}
                      </button>

                      <button
                        type="button"
                        className="resource-cancel-button"
                        onClick={closeForm}
                        disabled={saving}
                      >
                        Cancel
                      </button>

                    </div>

                  </form>

                </SectionCard>

              )}


              {/* RESOURCE TABLE */}

              <SectionCard title="Resource Inventory">

                <SearchFilters>

                  <input
                    type="search"
                    placeholder="Search resource or category..."
                    value={search}
                    onChange={e => setSearch(e.target.value)}
                  />

                  <select
                    value={stockFilter}
                    onChange={e => setStockFilter(e.target.value)}
                  >
                    <option value="All">All Stock Levels</option>
                    <option value="available">Available</option>
                    <option value="low_stock">Low Stock</option>
                    <option value="out_of_stock">Out of Stock</option>
                  </select>

                </SearchFilters>


                <DataTable
                  columns={resourceColumns}
                  data={resourceRows}
                  rowKey="resourceId"
                  emptyMessage="No resources found for this location."
                />

              </SectionCard>

            </>

          )}

        </>

      )}

    </div>

  );

}


export default Resources;