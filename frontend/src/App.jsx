import {
  BrowserRouter,
  Routes,
  Route,
  Navigate,
  useLocation,
} from "react-router-dom";
import { useAuth } from "./context/AuthContext";
import Sidebar from "./components/Sidebar";
import Home from "./pages/Home/Home";
import Dashboard from "./pages/Dashboard/Dashboard";
import Locations from "./pages/Locations/Locations";
import Disasters from "./pages/Disasters/Disasters";
import ImpactStatistics from "./pages/ImpactStatistics/ImpactStatistics";
import Shelters from "./pages/Shelters/Shelters";
import Resources from "./pages/Resources/Resources";
import Allocations from "./pages/Allocations/Allocations";
import Volunteers from "./pages/Volunteers/Volunteers";
import VolunteerVerification from "./pages/VolunteerVerification/VolunteerVerification";
import VolunteerShelterReports from "./pages/VolunteerShelterReports/VolunteerShelterReports";
import OccupancyReports from "./pages/OccupancyReports/OccupancyReports";
import Donations from "./pages/Donations/Donations";
import Analytics from "./pages/Analytics/Analytics";
import Profile from "./pages/Profile/Profile";
import Login from "./pages/Login/Login";
import Register from "./pages/Register/Register";
import UserManagement from "./pages/UserManagement/UserManagement";
import Donate from "./pages/Donate/Donate";
import "./styles/Modules.css";
import "./App.css";

// Blocks a page unless the user is signed in (and, optionally, has one of the
// listed roles). The backend enforces the same rules - this only decides what
// the interface shows.
function Protected({ children, roles }) {
  const { loading, isAuthenticated, user } = useAuth();
  const location = useLocation();

  if (loading) return <div className="auth-loading">Loading ReliefSync...</div>;
  if (!isAuthenticated) {
    return <Navigate to="/login" replace state={{ from: location }} />;
  }
  if (roles && !roles.includes(String(user?.role || "").toLowerCase())) {
    return <Navigate to="/dashboard" replace />;
  }
  return children;
}

function AppLayout() {
  const { loading, isAuthenticated } = useAuth();
  const location = useLocation();
  const path = location.pathname;
  const publicPaths = ["/", "/login", "/register", "/donate"];
  const isPublicPath = publicPaths.includes(path);

  if (loading) return <div className="auth-loading">Loading ReliefSync...</div>;

  // A signed-in user opening the sign-in route goes to the dashboard.
  if (isAuthenticated && path === "/login") {
    return <Navigate to="/dashboard" replace />;
  }

  // The public homepage is shared by visitors and signed-in users.
  // Signed-in users keep their management sidebar while viewing it.
  const showSidebar = isAuthenticated && (path === "/" || !isPublicPath);
  const isStandalonePublicPage = isPublicPath && !showSidebar;
  const protectedPage = (element, roles) => <Protected roles={roles}>{element}</Protected>;

  return (
    <div className={showSidebar ? "authenticated-shell" : isStandalonePublicPage ? "public-shell" : "app-layout"}>
      {showSidebar && <Sidebar />}
      <main className={isStandalonePublicPage ? "public-main" : showSidebar && path === "/" ? "public-main authenticated-public-main" : "main-content"}>
        <Routes>
          <Route path="/" element={<Home />} />
          <Route path="/login" element={<Login />} />
          <Route path="/register" element={<Register />} />
          <Route path="/donate" element={<Donate />} />
          <Route path="/dashboard" element={protectedPage(<Dashboard />)} />
          <Route path="/locations" element={protectedPage(<Locations />, ["admin", "coordinator", "ngo"])} />
          <Route path="/disasters" element={protectedPage(<Disasters />, ["admin", "coordinator", "ngo", "volunteer"])} />
          <Route path="/impact" element={protectedPage(<ImpactStatistics />, ["admin", "coordinator", "ngo"])} />
          <Route path="/shelters" element={protectedPage(<Shelters />, ["admin", "coordinator", "ngo", "volunteer"])} />
          <Route path="/resources" element={protectedPage(<Resources />, ["admin", "coordinator", "ngo", "volunteer"])} />
          <Route path="/allocations" element={protectedPage(<Allocations />, ["admin", "coordinator", "ngo"])} />
          <Route path="/volunteers" element={protectedPage(<Volunteers />, ["admin", "coordinator", "ngo"])} />
          <Route path="/volunteer-verifications" element={protectedPage(<VolunteerVerification />, ["coordinator", "ngo"])} />
          <Route path="/volunteer-verifications/:volunteerId" element={protectedPage(<VolunteerVerification />, ["coordinator", "ngo"])} />
          <Route path="/volunteer-verifications/exceptions" element={protectedPage(<VolunteerVerification exceptions />, ["admin"])} />
          <Route path="/volunteer/shelter-reports" element={protectedPage(<VolunteerShelterReports />, ["volunteer"])} />
          <Route path="/occupancy-reports" element={protectedPage(<OccupancyReports />, ["admin", "coordinator", "ngo"])} />
          <Route path="/donations" element={protectedPage(<Donations />, ["admin", "coordinator", "ngo"])} />
          <Route path="/analytics" element={protectedPage(<Analytics />, ["admin", "coordinator", "ngo"])} />
          <Route path="/profile" element={protectedPage(<Profile />)} />
          <Route path="/users" element={protectedPage(<UserManagement />, ["admin"])} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </main>
    </div>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <AppLayout />
    </BrowserRouter>
  );
}
