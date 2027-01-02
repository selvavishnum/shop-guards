import os
import json
import secrets
from datetime import date

import psycopg2
import psycopg2.extras

DATABASE_URL = os.environ.get("DATABASE_URL", "")

DEFAULT_FEATURES = '{"theft":true,"vehicle":false,"human_tracking":false,"staff":false,"face":false,"product":false,"behavior":false}'


def get_conn():
    conn = psycopg2.connect(DATABASE_URL, cursor_factory=psycopg2.extras.RealDictCursor)
    return conn


def _exec(conn, sql, params=()):
    """psycopg2 connections don't have sqlite3's conn.execute() shortcut —
    this keeps every call site below looking the same (conn.execute(...).
    fetchone()/.fetchall() chaining), just through an explicit cursor."""
    cur = conn.cursor()
    cur.execute(sql, params)
    return cur


def init_db():
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("""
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
            created_at      TEXT DEFAULT to_char(NOW(), 'YYYY-MM-DD HH24:MI:SS')
        );

        CREATE TABLE IF NOT EXISTS alerts (
            id              SERIAL PRIMARY KEY,
            camera_serial   TEXT NOT NULL,
            camera_name     TEXT NOT NULL,
            alert_type      TEXT NOT NULL,
            monitor_type    TEXT NOT NULL DEFAULT 'theft',
            person_count    INTEGER DEFAULT 0,
            vehicle_count   INTEGER DEFAULT 0,
            confidence      REAL DEFAULT 0.0,
            annotated_b64   TEXT DEFAULT '',
            created_at      TEXT DEFAULT to_char(NOW(), 'YYYY-MM-DD HH24:MI:SS')
        );

        CREATE TABLE IF NOT EXISTS customer_visits (
            id              SERIAL PRIMARY KEY,
            camera_serial   TEXT NOT NULL,
            dwell_seconds   REAL NOT NULL,
            ended_at        TEXT DEFAULT to_char(NOW(), 'YYYY-MM-DD HH24:MI:SS')
        );
        CREATE INDEX IF NOT EXISTS idx_visits_ended ON customer_visits(ended_at);

        CREATE TABLE IF NOT EXISTS daily_counts (
            id              SERIAL PRIMARY KEY,
            camera_serial   TEXT NOT NULL,
            date            TEXT NOT NULL,
            customer_count  INTEGER DEFAULT 0,
            drawer_count    INTEGER DEFAULT 0,
            vehicle_count   INTEGER DEFAULT 0,
            UNIQUE(camera_serial, date)
        );

        CREATE TABLE IF NOT EXISTS staff (
            id          SERIAL PRIMARY KEY,
            name        TEXT NOT NULL,
            role        TEXT DEFAULT 'staff',
            face_b64    TEXT DEFAULT '',
            embedding   TEXT DEFAULT '',
            active      INTEGER DEFAULT 1,
            created_at  TEXT DEFAULT to_char(NOW(), 'YYYY-MM-DD HH24:MI:SS')
        );

        CREATE TABLE IF NOT EXISTS attendance (
            id              SERIAL PRIMARY KEY,
            staff_id        INTEGER NOT NULL,
            staff_name      TEXT NOT NULL,
            camera_serial   TEXT NOT NULL,
            event_type      TEXT NOT NULL DEFAULT 'in',
            confidence      REAL DEFAULT 0.0,
            created_at      TEXT DEFAULT to_char(NOW(), 'YYYY-MM-DD HH24:MI:SS')
        );

        CREATE TABLE IF NOT EXISTS settings (
            key     TEXT PRIMARY KEY,
            value   TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_alerts_time      ON alerts(created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_alerts_camera    ON alerts(camera_serial);
        CREATE INDEX IF NOT EXISTS idx_attendance_staff ON attendance(staff_id);
        CREATE INDEX IF NOT EXISTS idx_attendance_time  ON attendance(created_at DESC);

        INSERT INTO settings VALUES ('scan_interval',   '60')    ON CONFLICT (key) DO NOTHING;
        INSERT INTO settings VALUES ('crowd_threshold', '5')     ON CONFLICT (key) DO NOTHING;
        INSERT INTO settings VALUES ('shop_open',       '08:00') ON CONFLICT (key) DO NOTHING;
        INSERT INTO settings VALUES ('shop_close',      '22:00') ON CONFLICT (key) DO NOTHING;
        INSERT INTO settings VALUES ('email_to',        '')      ON CONFLICT (key) DO NOTHING;
        INSERT INTO settings VALUES ('email_from',      '')      ON CONFLICT (key) DO NOTHING;
        INSERT INTO settings VALUES ('email_password',  '')      ON CONFLICT (key) DO NOTHING;
        INSERT INTO settings VALUES ('alert_cooldown',  '180')   ON CONFLICT (key) DO NOTHING;
        INSERT INTO settings VALUES ('idle_threshold',  '5')     ON CONFLICT (key) DO NOTHING;
        INSERT INTO settings VALUES ('whatsapp_to',     '')      ON CONFLICT (key) DO NOTHING;
        INSERT INTO settings VALUES ('twilio_sid',      '')      ON CONFLICT (key) DO NOTHING;
        INSERT INTO settings VALUES ('twilio_token',    '')      ON CONFLICT (key) DO NOTHING;

        ALTER TABLE cameras ADD COLUMN IF NOT EXISTS vehicle_count     TEXT DEFAULT '0';
        ALTER TABLE alerts  ADD COLUMN IF NOT EXISTS vehicle_count     INTEGER DEFAULT 0;
        ALTER TABLE staff   ADD COLUMN IF NOT EXISTS embedding         TEXT DEFAULT '';
        ALTER TABLE cameras ADD COLUMN IF NOT EXISTS source            TEXT DEFAULT 'rtsp';
        ALTER TABLE cameras ADD COLUMN IF NOT EXISTS ezviz_serial      TEXT DEFAULT '';
        ALTER TABLE cameras ADD COLUMN IF NOT EXISTS ezviz_channel     TEXT DEFAULT '1';
        ALTER TABLE cameras ADD COLUMN IF NOT EXISTS last_snapshot_at  TEXT DEFAULT '';
        ALTER TABLE cameras ADD COLUMN IF NOT EXISTS connection_mode   TEXT DEFAULT '';
        ALTER TABLE cameras ADD COLUMN IF NOT EXISTS active_persons    INTEGER DEFAULT 0;

        INSERT INTO settings VALUES ('ezviz_app_key',       '') ON CONFLICT (key) DO NOTHING;
        INSERT INTO settings VALUES ('ezviz_app_secret',    '') ON CONFLICT (key) DO NOTHING;
        INSERT INTO settings VALUES ('ezviz_api_base',      '') ON CONFLICT (key) DO NOTHING;
        INSERT INTO settings VALUES ('ezviz_access_token',  '') ON CONFLICT (key) DO NOTHING;
        INSERT INTO settings VALUES ('ezviz_token_expiry',  '') ON CONFLICT (key) DO NOTHING;
    """)
    conn.commit()
    conn.close()


def ensure_agent_key():
    """Generate a persistent on-site agent key on first boot if absent."""
    conn = get_conn()
    row = _exec(conn, "SELECT value FROM settings WHERE key='agent_key'").fetchone()
    if not row or not row["value"]:
        key = "sg_" + secrets.token_urlsafe(24)
        _exec(conn, "INSERT INTO settings VALUES ('agent_key', %s) ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value", (key,))
        conn.commit()
    else:
        key = row["value"]
    conn.close()
    return key


def get_setting(key, default=""):
    conn = get_conn()
    row = _exec(conn, "SELECT value FROM settings WHERE key=%s", (key,)).fetchone()
    conn.close()
    return row["value"] if row else default


def set_setting(key, value):
    conn = get_conn()
    _exec(conn, "INSERT INTO settings VALUES (%s,%s) ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value", (key, value))
    conn.commit()
    conn.close()


def get_all_settings():
    conn = get_conn()
    rows = _exec(conn, "SELECT key, value FROM settings").fetchall()
    conn.close()
    return {r["key"]: r["value"] for r in rows}


def add_camera(serial, name, location, rtsp_url, monitor_type, features=None,
                source="rtsp", ezviz_serial="", ezviz_channel=1):
    conn = get_conn()
    _exec(conn,
        "INSERT INTO cameras"
        " (serial,name,location,rtsp_url,monitor_type,features,source,ezviz_serial,ezviz_channel)"
        " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)"
        " ON CONFLICT (serial) DO UPDATE SET"
        " name=EXCLUDED.name, location=EXCLUDED.location, rtsp_url=EXCLUDED.rtsp_url,"
        " monitor_type=EXCLUDED.monitor_type, features=EXCLUDED.features, source=EXCLUDED.source,"
        " ezviz_serial=EXCLUDED.ezviz_serial, ezviz_channel=EXCLUDED.ezviz_channel",
        (serial, name, location, rtsp_url, monitor_type, features or DEFAULT_FEATURES,
         source, ezviz_serial, ezviz_channel),
    )
    conn.commit()
    conn.close()


def get_cameras():
    conn = get_conn()
    rows = _exec(conn, "SELECT * FROM cameras ORDER BY name").fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_camera(serial):
    conn = get_conn()
    row = _exec(conn, "SELECT * FROM cameras WHERE serial=%s", (serial,)).fetchone()
    conn.close()
    return dict(row) if row else None


def update_camera(serial, **kwargs):
    conn = get_conn()
    allowed = {"name","location","rtsp_url","monitor_type","enabled","zones","features",
               "source","ezviz_serial","ezviz_channel"}
    for k, v in kwargs.items():
        if k in allowed and v is not None:
            _exec(conn, f"UPDATE cameras SET {k}=%s WHERE serial=%s", (v, serial))
    conn.commit()
    conn.close()


def delete_camera(serial):
    conn = get_conn()
    _exec(conn, "DELETE FROM cameras WHERE serial=%s", (serial,))
    conn.commit()
    conn.close()


def update_snapshot(serial, b64, connection_mode=None):
    conn = get_conn()
    if connection_mode:
        _exec(conn,
            "UPDATE cameras SET last_snapshot=%s, last_snapshot_at=to_char(NOW(),'YYYY-MM-DD HH24:MI:SS'), connection_mode=%s WHERE serial=%s",
            (b64, connection_mode, serial),
        )
    else:
        _exec(conn,
            "UPDATE cameras SET last_snapshot=%s, last_snapshot_at=to_char(NOW(),'YYYY-MM-DD HH24:MI:SS') WHERE serial=%s",
            (b64, serial),
        )
    conn.commit()
    conn.close()


def update_active_persons(serial, count):
    conn = get_conn()
    _exec(conn, "UPDATE cameras SET active_persons=%s WHERE serial=%s", (count, serial))
    conn.commit()
    conn.close()


def log_customer_visit(serial, dwell_seconds):
    conn = get_conn()
    _exec(conn,
        "INSERT INTO customer_visits (camera_serial, dwell_seconds) VALUES (%s,%s)",
        (serial, dwell_seconds),
    )
    conn.commit()
    conn.close()


def get_presence_summary():
    conn = get_conn()
    customers_now = _exec(conn,
        "SELECT COALESCE(SUM(active_persons),0) as c FROM cameras WHERE enabled=1"
    ).fetchone()["c"]
    row = _exec(conn,
        "SELECT COUNT(*) as n, COALESCE(AVG(dwell_seconds),0) as avg_dwell"
        " FROM customer_visits WHERE LEFT(ended_at,10) = to_char(CURRENT_DATE,'YYYY-MM-DD')"
    ).fetchone()
    conn.close()
    return {
        "customers_now":          customers_now,
        "visits_today":           row["n"],
        "avg_dwell_seconds_today": round(float(row["avg_dwell"]), 1),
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
    alerts = _exec(conn,
        "SELECT created_at, camera_name, alert_type, person_count, vehicle_count "
        "FROM alerts ORDER BY created_at DESC LIMIT %s", (limit,)
    ).fetchall()
    attendance = _exec(conn,
        "SELECT created_at, staff_name, event_type FROM attendance "
        "ORDER BY created_at DESC LIMIT %s", (limit,)
    ).fetchall()
    visits = _exec(conn,
        "SELECT v.ended_at, v.dwell_seconds, COALESCE(c.name, v.camera_serial) as camera_name "
        "FROM customer_visits v LEFT JOIN cameras c ON c.serial = v.camera_serial "
        "WHERE v.dwell_seconds >= 5 ORDER BY v.ended_at DESC LIMIT %s", (limit,)
    ).fetchall()
    conn.close()

    events = []
    for a in alerts:
        text  = _TIMELINE_ALERT_TEXT.get(a["alert_type"], a["alert_type"])
        extra = f" ({a['person_count']} person{'s' if a['person_count'] != 1 else ''})" if a["person_count"] else ""
        events.append({
            "time": str(a["created_at"]), "kind": "alert", "alert_type": a["alert_type"],
            "narrative": f"{text} at {a['camera_name']}{extra}",
        })
    for a in attendance:
        verb = "checked in" if a["event_type"] == "in" else "checked out"
        events.append({
            "time": str(a["created_at"]), "kind": "attendance",
            "narrative": f"{a['staff_name']} {verb}",
        })
    for v in visits:
        events.append({
            "time": str(v["ended_at"]), "kind": "visit",
            "narrative": f"Customer visit ended at {v['camera_name']} — in view for {_format_duration(v['dwell_seconds'])}",
        })

    events.sort(key=lambda e: e["time"], reverse=True)
    return events[:limit]


def inc_empty_scans(serial):
    conn = get_conn()
    _exec(conn, "UPDATE cameras SET empty_scans=empty_scans+1 WHERE serial=%s", (serial,))
    conn.commit()
    conn.close()


def reset_empty_scans(serial):
    conn = get_conn()
    _exec(conn, "UPDATE cameras SET empty_scans=0 WHERE serial=%s", (serial,))
    conn.commit()
    conn.close()


def inc_daily(serial, kind="customer"):
    conn = get_conn()
    today = date.today().isoformat()
    _exec(conn,
        "INSERT INTO daily_counts (camera_serial,date) VALUES (%s,%s) ON CONFLICT (camera_serial,date) DO NOTHING",
        (serial, today),
    )
    col_map = {"customer": "customer_count", "drawer": "drawer_count", "vehicle": "vehicle_count"}
    col = col_map.get(kind, "customer_count")
    _exec(conn, f"UPDATE daily_counts SET {col}={col}+1 WHERE camera_serial=%s AND date=%s", (serial, today))
    conn.commit()
    conn.close()


def save_alert(serial, name, alert_type, monitor_type, person_count, confidence, b64="", vehicle_count=0):
    conn = get_conn()
    _exec(conn,
        "INSERT INTO alerts (camera_serial,camera_name,alert_type,monitor_type,person_count,vehicle_count,confidence,annotated_b64) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
        (serial, name, alert_type, monitor_type, person_count, vehicle_count, confidence, b64),
    )
    conn.commit()
    conn.close()


def get_alerts(page=0, page_size=20, camera_serial=None, alert_type=None, monitor_type=None):
    conn = get_conn()
    where, params = ["1=1"], []
    if camera_serial:
        where.append("camera_serial=%s"); params.append(camera_serial)
    if alert_type:
        where.append("alert_type=%s"); params.append(alert_type)
    if monitor_type:
        where.append("monitor_type=%s"); params.append(monitor_type)
    ws = " AND ".join(where)
    total = _exec(conn, f"SELECT COUNT(*) as c FROM alerts WHERE {ws}", params).fetchone()["c"]
    rows  = _exec(conn,
        f"SELECT * FROM alerts WHERE {ws} ORDER BY created_at DESC LIMIT %s OFFSET %s",
        params + [page_size, page * page_size],
    ).fetchall()
    conn.close()
    return {"total": total, "alerts": [dict(r) for r in rows]}


def get_stats():
    conn = get_conn()
    today_alerts = _exec(conn,
        "SELECT COUNT(*) as c FROM alerts WHERE LEFT(created_at,10) = to_char(CURRENT_DATE,'YYYY-MM-DD')"
    ).fetchone()["c"]
    by_monitor = _exec(conn,
        "SELECT monitor_type, COUNT(*) as cnt FROM alerts WHERE LEFT(created_at,10) = to_char(CURRENT_DATE,'YYYY-MM-DD') GROUP BY monitor_type"
    ).fetchall()
    by_alert_type = _exec(conn,
        "SELECT alert_type, COUNT(*) as cnt FROM alerts WHERE LEFT(created_at,10) = to_char(CURRENT_DATE,'YYYY-MM-DD') GROUP BY alert_type ORDER BY cnt DESC"
    ).fetchall()
    hourly = _exec(conn,
        "SELECT SUBSTRING(created_at FROM 12 FOR 2) as hour, COUNT(*) as cnt FROM alerts"
        " WHERE LEFT(created_at,10) = to_char(CURRENT_DATE,'YYYY-MM-DD') GROUP BY hour ORDER BY hour"
    ).fetchall()
    top_cameras = _exec(conn,
        "SELECT camera_name, COUNT(*) as cnt FROM alerts WHERE LEFT(created_at,10) = to_char(CURRENT_DATE,'YYYY-MM-DD')"
        " GROUP BY camera_serial, camera_name ORDER BY cnt DESC LIMIT 10"
    ).fetchall()
    customers = _exec(conn,
        "SELECT COALESCE(SUM(customer_count),0) as c FROM daily_counts WHERE date=%s", (date.today().isoformat(),)
    ).fetchone()["c"]
    drawers = _exec(conn,
        "SELECT COALESCE(SUM(drawer_count),0) as c FROM daily_counts WHERE date=%s", (date.today().isoformat(),)
    ).fetchone()["c"]
    vehicles = _exec(conn,
        "SELECT COALESCE(SUM(vehicle_count),0) as c FROM daily_counts WHERE date=%s", (date.today().isoformat(),)
    ).fetchone()["c"]
    items_activity = _exec(conn,
        "SELECT COUNT(*) as c FROM alerts WHERE alert_type='item_activity' AND LEFT(created_at,10) = to_char(CURRENT_DATE,'YYYY-MM-DD')"
    ).fetchone()["c"]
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
    cams = _exec(conn,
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
            age = now - _time.mktime(_time.strptime(ts[:19], "%Y-%m-%d %H:%M:%S"))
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
    cur = _exec(conn,
        "INSERT INTO staff (name,role,face_b64,embedding) VALUES (%s,%s,%s,'') RETURNING id",
        (name, role, face_b64),
    )
    sid = cur.fetchone()["id"]
    conn.commit()
    conn.close()
    return sid


def get_staff_list():
    conn = get_conn()
    rows = _exec(conn,
        "SELECT id,name,role,active,created_at,"
        " (embedding IS NOT NULL AND embedding != '') as enrolled"
        " FROM staff ORDER BY name"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_pending_staff():
    """Staff with an enrollment photo but no computed embedding yet."""
    conn = get_conn()
    rows = _exec(conn,
        "SELECT id,name,face_b64 FROM staff"
        " WHERE (embedding IS NULL OR embedding='') AND face_b64 != ''"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def set_staff_embedding(staff_id, embedding_json):
    conn = get_conn()
    _exec(conn, "UPDATE staff SET embedding=%s, face_b64='' WHERE id=%s", (embedding_json, staff_id))
    conn.commit()
    conn.close()


def get_enrolled_staff():
    """Returns [{id, name, embedding: [floats]}] for active, enrolled staff."""
    conn = get_conn()
    rows = _exec(conn,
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
    _exec(conn, "DELETE FROM staff WHERE id=%s", (staff_id,))
    _exec(conn, "DELETE FROM attendance WHERE staff_id=%s", (staff_id,))
    conn.commit()
    conn.close()


def get_last_attendance(staff_id):
    conn = get_conn()
    row = _exec(conn,
        "SELECT event_type, created_at FROM attendance WHERE staff_id=%s ORDER BY created_at DESC LIMIT 1",
        (staff_id,),
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def log_attendance(staff_id, staff_name, camera_serial, confidence):
    """Toggles in/out based on the staff member's last event and records it."""
    last = get_last_attendance(staff_id)
    event_type = "in" if (not last or last["event_type"] == "out") else "out"
    conn = get_conn()
    _exec(conn,
        "INSERT INTO attendance (staff_id,staff_name,camera_serial,event_type,confidence) VALUES (%s,%s,%s,%s,%s)",
        (staff_id, staff_name, camera_serial, event_type, confidence),
    )
    conn.commit()
    conn.close()
    return event_type


def get_attendance(page=0, page_size=20, staff_id=None):
    conn = get_conn()
    where, params = ["1=1"], []
    if staff_id:
        where.append("staff_id=%s"); params.append(staff_id)
    ws = " AND ".join(where)
    total = _exec(conn, f"SELECT COUNT(*) as c FROM attendance WHERE {ws}", params).fetchone()["c"]
    rows = _exec(conn,
        f"SELECT * FROM attendance WHERE {ws} ORDER BY created_at DESC LIMIT %s OFFSET %s",
        params + [page_size, page * page_size],
    ).fetchall()
    conn.close()
    return {"total": total, "events": [dict(r) for r in rows]}


def get_attendance_today_summary():
    conn = get_conn()
    latest = _exec(conn, """
        SELECT a.staff_id, a.staff_name, a.event_type as status, a.created_at as last_time
        FROM attendance a
        INNER JOIN (
            SELECT staff_id, MAX(id) as max_id
            FROM attendance WHERE LEFT(created_at,10) = to_char(CURRENT_DATE,'YYYY-MM-DD')
            GROUP BY staff_id
        ) latest ON a.staff_id=latest.staff_id AND a.id=latest.max_id
    """).fetchall()
    first_in_rows = _exec(conn, """
        SELECT staff_id, MIN(created_at) as first_in
        FROM attendance WHERE LEFT(created_at,10) = to_char(CURRENT_DATE,'YYYY-MM-DD') AND event_type='in'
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
