import sqlite3
import os
import json
import secrets
from datetime import date

DB_PATH = os.environ.get("DB_PATH", "shopguard.db")

DEFAULT_FEATURES = '{"theft":true,"vehicle":false,"human_tracking":false,"staff":false,"face":false,"product":false,"behavior":false}'


def get_conn():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_conn()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS cameras (
            serial          TEXT PRIMARY KEY,
            name            TEXT NOT NULL,
            location        TEXT DEFAULT '',
            rtsp_url        TEXT NOT NULL DEFAULT '',
            monitor_type    TEXT NOT NULL DEFAULT 'theft',
            enabled         INTEGER NOT NULL DEFAULT 1,
            zones           TEXT DEFAULT '[]',
            features        TEXT DEFAULT '{"theft":true,"vehicle":false,"human_tracking":false,"staff":false,"face":false,"product":false,"behavior":false}',
            last_snapshot   TEXT DEFAULT '',
            empty_scans     INTEGER DEFAULT 0,
            created_at      TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS alerts (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            camera_serial   TEXT NOT NULL,
            camera_name     TEXT NOT NULL,
            alert_type      TEXT NOT NULL,
            monitor_type    TEXT NOT NULL DEFAULT 'theft',
            person_count    INTEGER DEFAULT 0,
            vehicle_count   INTEGER DEFAULT 0,
            confidence      REAL DEFAULT 0.0,
            annotated_b64   TEXT DEFAULT '',
            created_at      TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS customer_visits (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            camera_serial   TEXT NOT NULL,
            dwell_seconds   REAL NOT NULL,
            ended_at        TEXT DEFAULT (datetime('now'))
        );
        CREATE INDEX IF NOT EXISTS idx_visits_ended ON customer_visits(ended_at);

        CREATE TABLE IF NOT EXISTS daily_counts (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            camera_serial   TEXT NOT NULL,
            date            TEXT NOT NULL,
            customer_count  INTEGER DEFAULT 0,
            drawer_count    INTEGER DEFAULT 0,
            vehicle_count   INTEGER DEFAULT 0,
            UNIQUE(camera_serial, date)
        );

        CREATE TABLE IF NOT EXISTS staff (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            name        TEXT NOT NULL,
            role        TEXT DEFAULT 'staff',
            face_b64    TEXT DEFAULT '',
            embedding   TEXT DEFAULT '',
            active      INTEGER DEFAULT 1,
            created_at  TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS attendance (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            staff_id        INTEGER NOT NULL,
            staff_name      TEXT NOT NULL,
            camera_serial   TEXT NOT NULL,
            event_type      TEXT NOT NULL DEFAULT 'in',
            confidence      REAL DEFAULT 0.0,
            created_at      TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS settings (
            key     TEXT PRIMARY KEY,
            value   TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_alerts_time      ON alerts(created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_alerts_camera    ON alerts(camera_serial);
        CREATE INDEX IF NOT EXISTS idx_attendance_staff ON attendance(staff_id);
        CREATE INDEX IF NOT EXISTS idx_attendance_time  ON attendance(created_at DESC);

        INSERT OR IGNORE INTO settings VALUES ('scan_interval',   '60');
        INSERT OR IGNORE INTO settings VALUES ('crowd_threshold', '5');
        INSERT OR IGNORE INTO settings VALUES ('shop_open',       '08:00');
        INSERT OR IGNORE INTO settings VALUES ('shop_close',      '22:00');
        INSERT OR IGNORE INTO settings VALUES ('email_to',        '');
        INSERT OR IGNORE INTO settings VALUES ('email_from',      '');
        INSERT OR IGNORE INTO settings VALUES ('email_password',  '');
        INSERT OR IGNORE INTO settings VALUES ('alert_cooldown',  '180');
        INSERT OR IGNORE INTO settings VALUES ('idle_threshold',  '5');
        INSERT OR IGNORE INTO settings VALUES ('whatsapp_to',     '');
        INSERT OR IGNORE INTO settings VALUES ('twilio_sid',      '');
        INSERT OR IGNORE INTO settings VALUES ('twilio_token',    '');
    """)
    conn.commit()
    # Migrate existing tables
    for col, dflt in [
        ("features",      DEFAULT_FEATURES),
        ("vehicle_count", "0"),
    ]:
        try:
            conn.execute(f"ALTER TABLE cameras ADD COLUMN {col} TEXT DEFAULT '{dflt}'")
            conn.commit()
        except Exception:
            pass
    try:
        conn.execute("ALTER TABLE alerts ADD COLUMN vehicle_count INTEGER DEFAULT 0")
        conn.commit()
    except Exception:
        pass
    try:
        conn.execute("ALTER TABLE staff ADD COLUMN embedding TEXT DEFAULT ''")
        conn.commit()
    except Exception:
        pass
    for col, dflt_sql in [
        ("source",        "'rtsp'"),
        ("ezviz_serial",  "''"),
        ("ezviz_channel", "1"),
    ]:
        try:
            conn.execute(f"ALTER TABLE cameras ADD COLUMN {col} TEXT DEFAULT {dflt_sql}")
            conn.commit()
        except Exception:
            pass
    for key, default in [
        ("ezviz_app_key", ""), ("ezviz_app_secret", ""), ("ezviz_api_base", ""),
        ("ezviz_access_token", ""), ("ezviz_token_expiry", ""),
    ]:
        try:
            conn.execute("INSERT OR IGNORE INTO settings VALUES (?,?)", (key, default))
            conn.commit()
        except Exception:
            pass
    for col, sqltype, dflt_sql in [
        ("last_snapshot_at", "TEXT",    "''"),
        ("connection_mode",  "TEXT",    "''"),
        ("active_persons",   "INTEGER", "0"),
    ]:
        try:
            conn.execute(f"ALTER TABLE cameras ADD COLUMN {col} {sqltype} DEFAULT {dflt_sql}")
            conn.commit()
        except Exception:
            pass
    conn.close()


def ensure_agent_key():
    """Generate a persistent on-site agent key on first boot if absent."""
    conn = get_conn()
    row = conn.execute("SELECT value FROM settings WHERE key='agent_key'").fetchone()
    if not row or not row["value"]:
        key = "sg_" + secrets.token_urlsafe(24)
        conn.execute("INSERT OR REPLACE INTO settings VALUES ('agent_key', ?)", (key,))
        conn.commit()
    else:
        key = row["value"]
    conn.close()
    return key


def get_setting(key, default=""):
    conn = get_conn()
    row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    conn.close()
    return row["value"] if row else default


def set_setting(key, value):
    conn = get_conn()
    conn.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, value))
    conn.commit()
    conn.close()


def get_all_settings():
    conn = get_conn()
    rows = conn.execute("SELECT key, value FROM settings").fetchall()
    conn.close()
    return {r["key"]: r["value"] for r in rows}


def add_camera(serial, name, location, rtsp_url, monitor_type, features=None,
                source="rtsp", ezviz_serial="", ezviz_channel=1):
    conn = get_conn()
    conn.execute(
        "INSERT OR REPLACE INTO cameras"
        " (serial,name,location,rtsp_url,monitor_type,features,source,ezviz_serial,ezviz_channel)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        (serial, name, location, rtsp_url, monitor_type, features or DEFAULT_FEATURES,
         source, ezviz_serial, ezviz_channel),
    )
    conn.commit()
    conn.close()


def get_cameras():
    conn = get_conn()
    rows = conn.execute("SELECT * FROM cameras ORDER BY name").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_camera(serial):
    conn = get_conn()
    row = conn.execute("SELECT * FROM cameras WHERE serial=?", (serial,)).fetchone()
    conn.close()
    return dict(row) if row else None


def update_camera(serial, **kwargs):
    conn = get_conn()
    allowed = {"name","location","rtsp_url","monitor_type","enabled","zones","features",
               "source","ezviz_serial","ezviz_channel"}
    for k, v in kwargs.items():
        if k in allowed and v is not None:
            conn.execute(f"UPDATE cameras SET {k}=? WHERE serial=?", (v, serial))
    conn.commit()
    conn.close()


def delete_camera(serial):
    conn = get_conn()
    conn.execute("DELETE FROM cameras WHERE serial=?", (serial,))
    conn.commit()
    conn.close()


def update_snapshot(serial, b64, connection_mode=None):
    conn = get_conn()
    if connection_mode:
        conn.execute(
            "UPDATE cameras SET last_snapshot=?, last_snapshot_at=datetime('now'), connection_mode=? WHERE serial=?",
            (b64, connection_mode, serial),
        )
    else:
        conn.execute(
            "UPDATE cameras SET last_snapshot=?, last_snapshot_at=datetime('now') WHERE serial=?",
            (b64, serial),
        )
    conn.commit()
    conn.close()


def update_active_persons(serial, count):
    conn = get_conn()
    conn.execute("UPDATE cameras SET active_persons=? WHERE serial=?", (count, serial))
    conn.commit()
    conn.close()


def log_customer_visit(serial, dwell_seconds):
    conn = get_conn()
    conn.execute(
        "INSERT INTO customer_visits (camera_serial, dwell_seconds) VALUES (?,?)",
        (serial, dwell_seconds),
    )
    conn.commit()
    conn.close()


def get_presence_summary():
    conn = get_conn()
    customers_now = conn.execute(
        "SELECT COALESCE(SUM(active_persons),0) FROM cameras WHERE enabled=1"
    ).fetchone()[0]
    visits_today, avg_dwell = conn.execute(
        "SELECT COUNT(*), COALESCE(AVG(dwell_seconds),0) FROM customer_visits WHERE date(ended_at)=date('now')"
    ).fetchone()
    conn.close()
    return {
        "customers_now":          customers_now,
        "visits_today":           visits_today,
        "avg_dwell_seconds_today": round(avg_dwell, 1),
    }


# Local copy of the alert-type labels used only to build timeline narratives
# (alert_manager.py owns the canonical copy used for alerting/email — kept
# separate here to avoid a circular import between the two modules).
_TIMELINE_ALERT_TEXT = {
    "intrusion":          "Person detected in a restricted zone",
    "after_hours":        "Activity detected after closing hours",
    "crowd":              "Crowd threshold exceeded",
    "customer_entry":     "Customer entered",
    "drawer_open":        "Cash drawer opened",
    "drawer_no_customer": "Cash drawer opened with no customer present",
    "misbehavior":        "Unusual staff activity detected",
    "staff_idle":         "Staff idle for an extended period",
    "vehicle_detected":   "Vehicle detected",
    "phone_use":          "Phone use detected",
    "bag_suspicious":     "Bag near product zone — flagged for review",
    "item_activity":      "Customer spent time in the product area",
    "print_failed":       "Bill print failed",
}


def _format_duration(seconds):
    m, s = int(seconds // 60), int(seconds % 60)
    return f"{m}m {s}s" if m else f"{s}s"


def get_timeline(limit=50):
    """Merges alerts, staff attendance, and completed customer visits into one
    chronological feed with a plain-language narrative per entry — the
    "what's been happening" view, as opposed to Alerts' filterable raw list."""
    conn = get_conn()
    alerts = conn.execute(
        "SELECT created_at, camera_name, alert_type, person_count, vehicle_count "
        "FROM alerts ORDER BY created_at DESC LIMIT ?", (limit,)
    ).fetchall()
    attendance = conn.execute(
        "SELECT created_at, staff_name, event_type FROM attendance "
        "ORDER BY created_at DESC LIMIT ?", (limit,)
    ).fetchall()
    visits = conn.execute(
        "SELECT v.ended_at, v.dwell_seconds, COALESCE(c.name, v.camera_serial) as camera_name "
        "FROM customer_visits v LEFT JOIN cameras c ON c.serial = v.camera_serial "
        "WHERE v.dwell_seconds >= 5 ORDER BY v.ended_at DESC LIMIT ?", (limit,)
    ).fetchall()
    conn.close()

    events = []
    for a in alerts:
        text  = _TIMELINE_ALERT_TEXT.get(a["alert_type"], a["alert_type"])
        extra = f" ({a['person_count']} person{'s' if a['person_count'] != 1 else ''})" if a["person_count"] else ""
        events.append({
            "time": a["created_at"], "kind": "alert", "alert_type": a["alert_type"],
            "narrative": f"{text} at {a['camera_name']}{extra}",
        })
    for a in attendance:
        verb = "checked in" if a["event_type"] == "in" else "checked out"
        events.append({
            "time": a["created_at"], "kind": "attendance",
            "narrative": f"{a['staff_name']} {verb}",
        })
    for v in visits:
        events.append({
            "time": v["ended_at"], "kind": "visit",
            "narrative": f"Customer visit ended at {v['camera_name']} — in view for {_format_duration(v['dwell_seconds'])}",
        })

    events.sort(key=lambda e: e["time"], reverse=True)
    return events[:limit]


def inc_empty_scans(serial):
    conn = get_conn()
    conn.execute("UPDATE cameras SET empty_scans=empty_scans+1 WHERE serial=?", (serial,))
    conn.commit()
    conn.close()


def reset_empty_scans(serial):
    conn = get_conn()
    conn.execute("UPDATE cameras SET empty_scans=0 WHERE serial=?", (serial,))
    conn.commit()
    conn.close()


def inc_daily(serial, kind="customer"):
    conn = get_conn()
    today = date.today().isoformat()
    conn.execute(
        "INSERT OR IGNORE INTO daily_counts (camera_serial,date) VALUES (?,?)", (serial, today)
    )
    col_map = {"customer": "customer_count", "drawer": "drawer_count", "vehicle": "vehicle_count"}
    col = col_map.get(kind, "customer_count")
    conn.execute(f"UPDATE daily_counts SET {col}={col}+1 WHERE camera_serial=? AND date=?", (serial, today))
    conn.commit()
    conn.close()


def save_alert(serial, name, alert_type, monitor_type, person_count, confidence, b64="", vehicle_count=0):
    conn = get_conn()
    conn.execute(
        "INSERT INTO alerts (camera_serial,camera_name,alert_type,monitor_type,person_count,vehicle_count,confidence,annotated_b64) VALUES (?,?,?,?,?,?,?,?)",
        (serial, name, alert_type, monitor_type, person_count, vehicle_count, confidence, b64),
    )
    conn.commit()
    conn.close()


def get_alerts(page=0, page_size=20, camera_serial=None, alert_type=None, monitor_type=None):
    conn = get_conn()
    where, params = ["1=1"], []
    if camera_serial:
        where.append("camera_serial=?"); params.append(camera_serial)
    if alert_type:
        where.append("alert_type=?"); params.append(alert_type)
    if monitor_type:
        where.append("monitor_type=?"); params.append(monitor_type)
    ws = " AND ".join(where)
    total = conn.execute(f"SELECT COUNT(*) FROM alerts WHERE {ws}", params).fetchone()[0]
    rows  = conn.execute(
        f"SELECT * FROM alerts WHERE {ws} ORDER BY created_at DESC LIMIT ? OFFSET ?",
        params + [page_size, page * page_size],
    ).fetchall()
    conn.close()
    return {"total": total, "alerts": [dict(r) for r in rows]}


def get_stats():
    conn = get_conn()
    today_alerts = conn.execute(
        "SELECT COUNT(*) FROM alerts WHERE date(created_at)=date('now')"
    ).fetchone()[0]
    by_monitor = conn.execute(
        "SELECT monitor_type, COUNT(*) as cnt FROM alerts WHERE date(created_at)=date('now') GROUP BY monitor_type"
    ).fetchall()
    by_alert_type = conn.execute(
        "SELECT alert_type, COUNT(*) as cnt FROM alerts WHERE date(created_at)=date('now') GROUP BY alert_type ORDER BY cnt DESC"
    ).fetchall()
    hourly = conn.execute(
        "SELECT strftime('%H',created_at) as hour, COUNT(*) as cnt FROM alerts WHERE date(created_at)=date('now') GROUP BY hour ORDER BY hour"
    ).fetchall()
    top_cameras = conn.execute(
        "SELECT camera_name, COUNT(*) as cnt FROM alerts WHERE date(created_at)=date('now') GROUP BY camera_serial ORDER BY cnt DESC LIMIT 10"
    ).fetchall()
    customers = conn.execute(
        "SELECT COALESCE(SUM(customer_count),0) FROM daily_counts WHERE date=date('now')"
    ).fetchone()[0]
    drawers = conn.execute(
        "SELECT COALESCE(SUM(drawer_count),0) FROM daily_counts WHERE date=date('now')"
    ).fetchone()[0]
    vehicles = conn.execute(
        "SELECT COALESCE(SUM(vehicle_count),0) FROM daily_counts WHERE date=date('now')"
    ).fetchone()[0]
    items_activity = conn.execute(
        "SELECT COUNT(*) FROM alerts WHERE alert_type='item_activity' AND date(created_at)=date('now')"
    ).fetchone()[0]
    cams = get_cameras()
    conn.close()
    return {
        "today_alerts":        today_alerts,
        "customer_count_today": customers,
        "drawer_opens_today":  drawers,
        "vehicle_count_today": vehicles,
        "items_activity_today": items_activity,
        "total_cameras":       len(cams),
        "active_cameras":      sum(1 for c in cams if c.get("enabled", 1)),
        "by_monitor":          [dict(r) for r in by_monitor],
        "by_alert_type":       [dict(r) for r in by_alert_type],
        "hourly":              [dict(r) for r in hourly],
        "top_cameras":         [dict(r) for r in top_cameras],
    }


def get_system_status():
    """Aggregate LIVE / DEGRADED / OFFLINE status across every enabled camera,
    replacing the old binary 'websocket connected or not' signal. A camera
    counts as fresh if it reported within 2x the scan interval, stale within
    4x, and never/offline beyond that. Any camera reporting a non-primary
    connection_mode (e.g. an agent's ISAPI fallback) also marks the system
    DEGRADED even if every camera is individually "fresh"."""
    import time as _time

    conn = get_conn()
    cams = conn.execute(
        "SELECT serial, enabled, source, connection_mode, last_snapshot_at FROM cameras"
    ).fetchall()
    scan_interval = int(get_setting("scan_interval") or 60)
    agent_seen    = get_setting("agent_last_seen", "")
    conn.close()

    stale_after   = max(scan_interval * 2, 60)
    offline_after = max(scan_interval * 4, 180)
    now = _time.time()

    enabled_cams = [c for c in cams if c["enabled"]]
    fresh = stale = never = 0
    degraded_modes = set()

    for c in enabled_cams:
        ts = c["last_snapshot_at"] or ""
        mode = c["connection_mode"] or c["source"] or "rtsp"
        if not ts:
            never += 1
            continue
        try:
            age = now - _time.mktime(_time.strptime(ts, "%Y-%m-%d %H:%M:%S"))
        except Exception:
            never += 1
            continue
        if age <= stale_after:
            fresh += 1
            if mode not in ("rtsp", "ezviz_cloud", "agent", ""):
                degraded_modes.add(mode)
        elif age <= offline_after:
            stale += 1
        else:
            never += 1

    any_agent_cam = any((c["source"] == "agent") for c in cams)
    agent_age = None
    if agent_seen.isdigit():
        agent_age = now - int(agent_seen)

    if not enabled_cams:
        status, reason = "offline", "No cameras configured"
    elif fresh == 0:
        status, reason = "offline", "No camera has reported recently"
    elif stale > 0:
        status, reason = "degraded", f"{stale} camera(s) haven't reported recently"
    elif degraded_modes:
        status, reason = "degraded", f"Running in fallback mode: {', '.join(sorted(degraded_modes))}"
    elif any_agent_cam and agent_age is not None and agent_age > stale_after:
        status, reason = "degraded", "On-site agent heartbeat is delayed"
    else:
        status, reason = "live", "All cameras reporting normally"

    return {
        "status": status,
        "reason": reason,
        "cameras_fresh":  fresh,
        "cameras_stale":  stale,
        "cameras_never":  never,
        "degraded_modes": sorted(degraded_modes),
    }


# ── Staff / Face-Recognition Attendance ───────────────────────────────────────
# Enrollment photos are uploaded from the dashboard (staff.face_b64). The
# on-site agent (which already loads the face model locally) polls for
# not-yet-enrolled staff, computes a 512-d ArcFace embedding from the photo,
# and pushes it back — the raw photo is then discarded, only the embedding
# is kept. Matching against enrolled staff happens on the agent too (brute-
# force cosine similarity over a handful of embeddings is instant); the
# cloud only ever receives a match result, never a face.

def add_staff(name, role, face_b64):
    conn = get_conn()
    cur = conn.execute(
        "INSERT INTO staff (name,role,face_b64,embedding) VALUES (?,?,?,'')",
        (name, role, face_b64),
    )
    conn.commit()
    sid = cur.lastrowid
    conn.close()
    return sid


def get_staff_list():
    conn = get_conn()
    rows = conn.execute(
        "SELECT id,name,role,active,created_at,"
        " (embedding IS NOT NULL AND embedding != '') as enrolled"
        " FROM staff ORDER BY name"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_pending_staff():
    """Staff with an enrollment photo but no computed embedding yet."""
    conn = get_conn()
    rows = conn.execute(
        "SELECT id,name,face_b64 FROM staff"
        " WHERE (embedding IS NULL OR embedding='') AND face_b64 != ''"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def set_staff_embedding(staff_id, embedding_json):
    conn = get_conn()
    conn.execute("UPDATE staff SET embedding=?, face_b64='' WHERE id=?", (embedding_json, staff_id))
    conn.commit()
    conn.close()


def get_enrolled_staff():
    """Returns [{id, name, embedding: [floats]}] for active, enrolled staff."""
    conn = get_conn()
    rows = conn.execute(
        "SELECT id,name,embedding FROM staff"
        " WHERE embedding IS NOT NULL AND embedding != '' AND active=1"
    ).fetchall()
    conn.close()
    out = []
    for r in rows:
        try:
            emb = json.loads(r["embedding"])
        except Exception:
            continue
        out.append({"id": r["id"], "name": r["name"], "embedding": emb})
    return out


def delete_staff(staff_id):
    conn = get_conn()
    conn.execute("DELETE FROM staff WHERE id=?", (staff_id,))
    conn.execute("DELETE FROM attendance WHERE staff_id=?", (staff_id,))
    conn.commit()
    conn.close()


def get_last_attendance(staff_id):
    conn = get_conn()
    row = conn.execute(
        "SELECT event_type, created_at FROM attendance WHERE staff_id=? ORDER BY created_at DESC LIMIT 1",
        (staff_id,),
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def log_attendance(staff_id, staff_name, camera_serial, confidence):
    """Toggles in/out based on the staff member's last event and records it."""
    last = get_last_attendance(staff_id)
    event_type = "in" if (not last or last["event_type"] == "out") else "out"
    conn = get_conn()
    conn.execute(
        "INSERT INTO attendance (staff_id,staff_name,camera_serial,event_type,confidence) VALUES (?,?,?,?,?)",
        (staff_id, staff_name, camera_serial, event_type, confidence),
    )
    conn.commit()
    conn.close()
    return event_type


def get_attendance(page=0, page_size=20, staff_id=None):
    conn = get_conn()
    where, params = ["1=1"], []
    if staff_id:
        where.append("staff_id=?"); params.append(staff_id)
    ws = " AND ".join(where)
    total = conn.execute(f"SELECT COUNT(*) FROM attendance WHERE {ws}", params).fetchone()[0]
    rows = conn.execute(
        f"SELECT * FROM attendance WHERE {ws} ORDER BY created_at DESC LIMIT ? OFFSET ?",
        params + [page_size, page * page_size],
    ).fetchall()
    conn.close()
    return {"total": total, "events": [dict(r) for r in rows]}


def get_attendance_today_summary():
    conn = get_conn()
    latest = conn.execute("""
        SELECT a.staff_id, a.staff_name, a.event_type as status, a.created_at as last_time
        FROM attendance a
        INNER JOIN (
            SELECT staff_id, MAX(created_at) as max_created
            FROM attendance WHERE date(created_at)=date('now')
            GROUP BY staff_id
        ) latest ON a.staff_id=latest.staff_id AND a.created_at=latest.max_created
    """).fetchall()
    first_in_rows = conn.execute("""
        SELECT staff_id, MIN(created_at) as first_in
        FROM attendance WHERE date(created_at)=date('now') AND event_type='in'
        GROUP BY staff_id
    """).fetchall()
    conn.close()
    first_in_map = {r["staff_id"]: r["first_in"] for r in first_in_rows}
    return [
        {
            "staff_id":   r["staff_id"],
            "staff_name": r["staff_name"],
            "status":     r["status"],
            "first_in":   first_in_map.get(r["staff_id"]),
            "last_time":  r["last_time"],
        }
        for r in latest
    ]
