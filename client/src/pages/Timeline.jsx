import { useEffect, useState } from "react";
import { History, Bell, Users, UserCheck } from "lucide-react";
import { api } from "../services/api";

const KIND_ICON = { alert: Bell, attendance: UserCheck, visit: Users };

function timeAgo(iso) {
  if (!iso) return "";
  const then = new Date(iso.replace(" ", "T") + "Z").getTime();
  const diffMin = Math.round((Date.now() - then) / 60000);
  if (diffMin < 1)   return "just now";
  if (diffMin < 60)  return `${diffMin}m ago`;
  const h = Math.floor(diffMin / 60);
  if (h < 24) return `${h}h ago`;
  return iso.slice(0, 16).replace("T", " ");
}

export default function Timeline() {
  const [events,  setEvents]  = useState([]);
  const [loading, setLoading] = useState(true);

  const load = async () => {
    setLoading(true);
    try {
      const d = await api.getTimeline(80);
      setEvents(d.events || []);
    } finally { setLoading(false); }
  };

  useEffect(() => {
    load();
    const t = setInterval(load, 20000);
    return () => clearInterval(t);
  }, []);

  return (
    <>
      <div className="page-header">
        <div>
          <div className="page-title">Event Timeline</div>
          <div className="page-sub">Alerts, staff check-ins, and customer visits — in plain language</div>
        </div>
      </div>

      {loading && events.length === 0 ? (
        <div style={{ textAlign:"center", padding:"40px 0", color:"var(--muted)", fontSize:11, letterSpacing:"0.08em", textTransform:"uppercase" }}>
          Loading…
        </div>
      ) : events.length === 0 ? (
        <div className="card empty-state">
          <History size={36} strokeWidth={0.8} />
          <div className="empty-title">No Events Yet</div>
          <div className="empty-sub">Activity will appear here as cameras detect it.</div>
        </div>
      ) : (
        <div className="card" style={{ padding: 0 }}>
          {events.map((e, i) => {
            const Icon = KIND_ICON[e.kind] || History;
            return (
              <div key={i} style={{
                display: "flex", alignItems: "center", gap: 12,
                padding: "12px 18px",
                borderBottom: i < events.length - 1 ? "1px solid var(--border)" : "none",
              }}>
                <Icon size={14} strokeWidth={1.5} style={{ color: "var(--accent)", flexShrink: 0 }} />
                <div style={{ flex: 1, fontSize: 12 }}>{e.narrative}</div>
                <div style={{ fontSize: 10, color: "var(--muted)", flexShrink: 0, whiteSpace: "nowrap" }}>
                  {timeAgo(e.time)}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </>
  );
}
