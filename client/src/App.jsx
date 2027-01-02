import { Routes, Route, NavLink, useLocation } from "react-router-dom";
import { useEffect, useRef, useState } from "react";
import { LayoutGrid, Bell, BarChart2, Settings, Shield, Video, Users, Clock, Menu, X, History } from "lucide-react";
import Dashboard   from "./pages/Dashboard";
import Alerts      from "./pages/Alerts";
import Analytics   from "./pages/Analytics";
import Timeline    from "./pages/Timeline";
import SettingsPage from "./pages/Settings";
import CamerasPage from "./pages/Cameras";
import StaffPage   from "./pages/Staff";
import AttendancePage from "./pages/Attendance";
import { openAlertWS, api } from "./services/api";

const ALERT_LABELS = {
  intrusion:         "Zone Intrusion",
  after_hours:       "After-Hours",
  crowd:             "Crowd Alert",
  customer_entry:    "Customer Entry",
  drawer_open:       "Cash Drawer",
  drawer_no_customer:"Drawer — No Customer",
  misbehavior:       "Misbehavior",
  staff_idle:        "Staff Idle",
  vehicle_detected:  "Vehicle",
  phone_use:         "Phone Use",
  bag_suspicious:    "Suspicious Bag",
  item_activity:     "Product Area Activity",
  print_failed:      "Bill Print Failed",
};

export default function App() {
  const [toasts, setToasts] = useState([]);
  const [wsOk,   setWsOk]   = useState(false);
  const [sysStatus, setSysStatus] = useState(null);
  const [navOpen, setNavOpen] = useState(false);
  const wsRef = useRef(null);
  const location = useLocation();

  // cameras state for live snapshot updates
  const [liveCams, setLiveCams] = useState({});

  // Close the mobile nav drawer automatically whenever the route changes.
  useEffect(() => { setNavOpen(false); }, [location.pathname]);

  // Poll the aggregate LIVE/DEGRADED/OFFLINE status — richer than just the
  // raw websocket connection, since it reflects whether cameras are actually
  // reporting fresh data (and catches an agent stuck in ISAPI fallback mode).
  useEffect(() => {
    let cancelled = false;
    const load = () => {
      api.getSystemStatus().then(s => { if (!cancelled) setSysStatus(s); }).catch(() => {});
    };
    load();
    const t = setInterval(load, 15000);
    return () => { cancelled = true; clearInterval(t); };
  }, []);

  useEffect(() => {
    function connect() {
      const ws = openAlertWS((event) => {
        if (event.type === "snapshot") {
          setLiveCams(prev => ({
            ...prev,
            [event.camera_serial]: {
              b64:          event.b64,
              person_count: event.person_count,
              vehicle_count:event.vehicle_count,
              timestamp:    event.timestamp,
            }
          }));
          return;
        }
        if (event.type === "alert" || event.type === "attendance") {
          const id = Date.now();
          setToasts(t => [...t.slice(-4), { id, event }]);
          setTimeout(() => setToasts(t => t.filter(x => x.id !== id)), 5000);
        }
      });
      ws.onopen  = () => setWsOk(true);
      ws.onclose = () => { setWsOk(false); setTimeout(connect, 3000); };
      ws.onerror = () => ws.close();
      wsRef.current = ws;
    }
    connect();
    return () => wsRef.current?.close();
  }, []);

  // Combine raw websocket connectivity with the backend's aggregate camera
  // freshness check into one of three states the topbar badge shows.
  const connState = !wsOk
    ? "offline"
    : sysStatus?.status === "degraded"
      ? "degraded"
      : sysStatus?.status === "offline"
        ? "offline"
        : "live";
  const connLabel = { live: "Live", degraded: "Degraded", offline: "Offline" }[connState];

  return (
    <div className="layout">
      <header className="topbar">
        <button className="menu-btn" onClick={() => setNavOpen(o => !o)} aria-label="Menu">
          {navOpen ? <X size={18} strokeWidth={1.5} /> : <Menu size={18} strokeWidth={1.5} />}
        </button>
        <div className="topbar-logo">
          <Shield size={16} strokeWidth={1.5} />
          ShopGuard AI
        </div>
        <div className={`topbar-status status-${connState}`} title={sysStatus?.reason || ""}>
          <div className={`status-dot status-dot-${connState}`} />
          {connLabel}
        </div>
      </header>

      {navOpen && <div className="nav-backdrop" onClick={() => setNavOpen(false)} />}

      <nav className={`sidebar${navOpen ? " open" : ""}`}>
        <div className="nav-section">Monitor</div>
        <NavLink to="/" end className={({ isActive }) => `nav-item${isActive ? " active" : ""}`}>
          <LayoutGrid size={14} strokeWidth={1.5} /> Dashboard
        </NavLink>
        <NavLink to="/alerts" className={({ isActive }) => `nav-item${isActive ? " active" : ""}`}>
          <Bell size={14} strokeWidth={1.5} /> Alerts
        </NavLink>

        <div className="nav-section">Insights</div>
        <NavLink to="/analytics" className={({ isActive }) => `nav-item${isActive ? " active" : ""}`}>
          <BarChart2 size={14} strokeWidth={1.5} /> Analytics
        </NavLink>
        <NavLink to="/timeline" className={({ isActive }) => `nav-item${isActive ? " active" : ""}`}>
          <History size={14} strokeWidth={1.5} /> Timeline
        </NavLink>
        <NavLink to="/attendance" className={({ isActive }) => `nav-item${isActive ? " active" : ""}`}>
          <Clock size={14} strokeWidth={1.5} /> Attendance
        </NavLink>

        <div className="nav-section">System</div>
        <NavLink to="/cameras" className={({ isActive }) => `nav-item${isActive ? " active" : ""}`}>
          <Video size={14} strokeWidth={1.5} /> Cameras
        </NavLink>
        <NavLink to="/staff" className={({ isActive }) => `nav-item${isActive ? " active" : ""}`}>
          <Users size={14} strokeWidth={1.5} /> Staff
        </NavLink>
        <NavLink to="/settings" className={({ isActive }) => `nav-item${isActive ? " active" : ""}`}>
          <Settings size={14} strokeWidth={1.5} /> Settings
        </NavLink>
      </nav>

      <main className="main">
        <Routes>
          <Route path="/"          element={<Dashboard liveCams={liveCams} />} />
          <Route path="/alerts"    element={<Alerts />} />
          <Route path="/analytics" element={<Analytics />} />
          <Route path="/timeline"  element={<Timeline />} />
          <Route path="/attendance" element={<AttendancePage />} />
          <Route path="/cameras"   element={<CamerasPage />} />
          <Route path="/staff"    element={<StaffPage />} />
          <Route path="/settings"  element={<SettingsPage />} />
        </Routes>
      </main>

      <div className="toast-container">
        {toasts.map(({ id, event }) => (
          <div key={id} className="toast">
            {event.type === "attendance" ? (
              <>
                <div className="toast-title">
                  {event.staff_name} — {event.event_type === "in" ? "Checked In" : "Checked Out"}
                </div>
                <div className="toast-body">
                  {event.camera_serial}{" · "}{event.time?.slice(11, 16)}
                </div>
              </>
            ) : event.alert_type === "print_failed" ? (
              <>
                <div className="toast-title">
                  {ALERT_LABELS.print_failed} — {event.camera_name}
                </div>
                <div className="toast-body">
                  {event.print_reason && `${event.print_reason}`}
                  {event.print_document && ` · ${event.print_document}`}
                  {" · "}{event.time?.slice(11, 16)}
                </div>
              </>
            ) : (
              <>
                <div className="toast-title">
                  {ALERT_LABELS[event.alert_type] || event.alert_type} — {event.camera_name}
                </div>
                <div className="toast-body">
                  {event.person_count > 0 && `${event.person_count} person${event.person_count !== 1 ? "s" : ""}`}
                  {event.vehicle_count > 0 && ` · ${event.vehicle_count} vehicle${event.vehicle_count !== 1 ? "s" : ""}`}
                  {" · "}{event.time?.slice(11, 16)}
                </div>
              </>
            )}
          </div>
        ))}
      </div>
    </div>
  );
}
