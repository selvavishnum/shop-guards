import asyncio
import json
import os
import time
from contextlib import asynccontextmanager
from dotenv import load_dotenv
from fastapi import FastAPI, WebSocket, WebSocketDisconnect, Query, Header
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

load_dotenv()

import database
import rtsp_client
import scheduler
import alert_manager
import ezviz_client


@asynccontextmanager
async def lifespan(app: FastAPI):
    database.init_db()
    database.ensure_agent_key()
    _seed_env_settings()
    try:
        scheduler.start_scheduler()
    except Exception:
        pass
    yield
    scheduler.stop_scheduler()


def _seed_env_settings():
    for key, env in [
        ("email_from",       "EMAIL_FROM"),
        ("email_password",   "EMAIL_PASSWORD"),
        ("email_to",         "EMAIL_TO"),
        ("ezviz_app_key",    "EZVIZ_APP_KEY"),
        ("ezviz_app_secret", "EZVIZ_APP_SECRET"),
        ("ezviz_api_base",   "EZVIZ_API_BASE"),
    ]:
        val = os.environ.get(env, "")
        if val:
            database.set_setting(key, val)


app = FastAPI(title="ShopGuard AI", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── Health ────────────────────────────────────────────────────────────────────

@app.get("/")
async def root():
    return {"app": "ShopGuard AI", "status": "running", "docs": "/docs"}


@app.get("/health")
async def health():
    return {"status": "ok"}


# ── Cameras ───────────────────────────────────────────────────────────────────

@app.get("/api/cameras")
async def get_cameras():
    return {"cameras": database.get_cameras()}


class CameraCreate(BaseModel):
    serial: str
    name: str
    location: str = ""
    rtsp_url: str = ""
    monitor_type: str = "theft"
    features: str | None = None
    source: str = "rtsp"              # rtsp | agent | ezviz_cloud
    ezviz_serial: str = ""
    ezviz_channel: int = 1


@app.post("/api/cameras")
async def add_camera(body: CameraCreate):
    if body.source == "ezviz_cloud" and not body.ezviz_serial:
        return JSONResponse({"error": "ezviz_serial is required for Ezviz Cloud cameras"}, status_code=400)
    if body.source == "rtsp" and not body.rtsp_url:
        return JSONResponse({"error": "rtsp_url is required"}, status_code=400)
    database.add_camera(
        body.serial, body.name, body.location, body.rtsp_url, body.monitor_type, body.features,
        body.source, body.ezviz_serial, body.ezviz_channel,
    )
    return {"ok": True}


class CameraUpdate(BaseModel):
    name: str | None = None
    location: str | None = None
    rtsp_url: str | None = None
    monitor_type: str | None = None
    enabled: int | None = None
    zones: str | None = None
    features: str | None = None
    source: str | None = None
    ezviz_serial: str | None = None
    ezviz_channel: int | None = None


@app.patch("/api/cameras/{serial}")
async def update_camera(serial: str, body: CameraUpdate):
    database.update_camera(serial, **{k: v for k, v in body.model_dump().items() if v is not None})
    return {"ok": True}


@app.delete("/api/cameras/{serial}")
async def delete_camera(serial: str):
    database.delete_camera(serial)
    return {"ok": True}


@app.post("/api/cameras/{serial}/test")
async def test_camera(serial: str):
    cam = database.get_camera(serial)
    if not cam:
        return JSONResponse({"error": "Camera not found"}, status_code=404)
    if cam.get("source") == "ezviz_cloud":
        image = await ezviz_client.capture_frame(cam.get("ezviz_serial", ""), int(cam.get("ezviz_channel", 1)))
        return {"ok": image is not None}
    if cam.get("source") == "agent":
        return {"ok": bool(cam.get("last_snapshot"))}
    ok = await rtsp_client.test_rtsp(cam["rtsp_url"])
    return {"ok": ok}


@app.get("/api/cameras/{serial}/snapshot")
async def get_snapshot(serial: str):
    cam = database.get_camera(serial)
    if not cam:
        return JSONResponse({"error": "Not found"}, status_code=404)
    return {"b64": cam.get("last_snapshot", "")}


# ── Alerts ────────────────────────────────────────────────────────────────────

@app.get("/api/alerts")
async def get_alerts(
    page: int = Query(0, ge=0),
    page_size: int = Query(20, ge=1, le=100),
    camera_serial: str | None = None,
    alert_type: str | None = None,
    monitor_type: str | None = None,
):
    return database.get_alerts(page, page_size, camera_serial, alert_type, monitor_type)


# ── Stats ─────────────────────────────────────────────────────────────────────

@app.get("/api/stats")
async def get_stats():
    return database.get_stats()


# ── Settings ──────────────────────────────────────────────────────────────────

def _ezviz_env_flags() -> dict:
    return {
        "key":    bool(os.environ.get("EZVIZ_APP_KEY")),
        "secret": bool(os.environ.get("EZVIZ_APP_SECRET")),
        "base":   bool(os.environ.get("EZVIZ_API_BASE")),
    }


@app.get("/api/settings")
async def get_settings():
    s = database.get_all_settings()
    s.pop("email_password", None)
    s.pop("ezviz_app_secret", None)
    s.pop("ezviz_access_token", None)
    s.pop("ezviz_token_expiry", None)

    env = _ezviz_env_flags()
    # App Key isn't as sensitive as the secret, but once it's set via Render
    # there's no reason to also surface it to the browser — hide it too.
    if env["key"]:
        s.pop("ezviz_app_key", None)
    if env["base"]:
        s.pop("ezviz_api_base", None)
    s["ezviz_key_env_managed"]    = env["key"]
    s["ezviz_secret_env_managed"] = env["secret"]
    s["ezviz_base_env_managed"]   = env["base"]
    s["ezviz_configured"] = bool(database.get_setting("ezviz_app_key") and _has_ezviz_secret())
    return s


def _has_ezviz_secret() -> bool:
    # We popped the secret above, so check the DB directly for whether one exists.
    return bool(database.get_setting("ezviz_app_secret"))


class SettingsBody(BaseModel):
    scan_interval:    str | None = None
    crowd_threshold:  str | None = None
    idle_threshold:   str | None = None
    shop_open:        str | None = None
    shop_close:       str | None = None
    email_to:         str | None = None
    email_from:       str | None = None
    email_password:   str | None = None
    alert_cooldown:   str | None = None
    ezviz_app_key:    str | None = None
    ezviz_app_secret: str | None = None
    ezviz_api_base:   str | None = None


@app.post("/api/settings")
async def save_settings(body: SettingsBody):
    data = {k: v for k, v in body.model_dump().items() if v is not None}

    # Env-managed Ezviz fields are authoritative once set on Render — never
    # let a web request (buggy client, stale tab, anything) override them.
    env = _ezviz_env_flags()
    if env["key"]:
        data.pop("ezviz_app_key", None)
    if env["secret"]:
        data.pop("ezviz_app_secret", None)
    if env["base"]:
        data.pop("ezviz_api_base", None)

    ezviz_changed = any(k in data for k in ("ezviz_app_key", "ezviz_app_secret", "ezviz_api_base"))
    for k, v in data.items():
        database.set_setting(k, v)
    if "scan_interval" in data:
        try:
            scheduler.update_interval(int(data["scan_interval"]))
        except Exception:
            pass
    if ezviz_changed:
        # New credentials invalidate any cached token — force a fresh one next use.
        database.set_setting("ezviz_access_token", "")
        database.set_setting("ezviz_token_expiry", "")
    return {"ok": True}


# ── Ezviz Cloud ───────────────────────────────────────────────────────────────
# Uses the App Key + App Secret saved in Settings to pull camera snapshots
# straight from Ezviz's cloud — no RTSP, no port forwarding, no on-site agent
# needed for cameras connected this way.

@app.get("/api/ezviz/test")
async def ezviz_test():
    return await ezviz_client.test_credentials()


@app.get("/api/ezviz/devices")
async def ezviz_devices():
    devices = await ezviz_client.list_devices()
    return {"devices": devices}


# ── On-site Agent ingest ──────────────────────────────────────────────────────
# The on-site agent runs YOLO locally in the shop (cameras stay on the LAN) and
# pushes detection results + snapshots here. RTSP credentials never leave the shop.

_REQUIRED_DET_KEYS = {
    "person_count": 0, "vehicle_count": 0, "bag_count": 0, "phone_count": 0,
    "in_zone_count": 0, "vehicle_in_zone": 0, "motion_score": 0.0,
    "annotated_b64": "", "persons": [], "vehicles": [], "bags": [], "phones": [],
}


def _normalize_detection(det: dict, monitor_type: str) -> dict:
    out = dict(_REQUIRED_DET_KEYS)
    out.update(det or {})
    out["monitor_type"] = monitor_type
    # persons must carry a "confidence" for downstream max() — backfill if missing
    out["persons"] = [
        p if isinstance(p, dict) and "confidence" in p else {"confidence": 0.0, **(p or {})}
        for p in (out.get("persons") or [])
    ]
    return out


class IngestBody(BaseModel):
    serial: str
    name: str | None = None
    location: str | None = None
    monitor_type: str = "theft"
    features: str | None = None
    snapshot_b64: str | None = ""
    detection: dict
    connection_mode: str | None = None   # "rtsp" | "isapi" | "offline" — reported by the agent
    presence: dict | None = None         # {"active_count": int, "ended_visits": [{"dwell_seconds": float}]}


@app.post("/api/ingest")
async def ingest(body: IngestBody, x_agent_key: str = Header(default="")):
    if not x_agent_key or x_agent_key != database.get_setting("agent_key"):
        return JSONResponse({"error": "invalid agent key"}, status_code=401)

    cam = database.get_camera(body.serial)
    if not cam:
        # Auto-register on first sight. RTSP stays on-site, so we store a placeholder.
        database.add_camera(
            body.serial, body.name or body.serial, body.location or "",
            "(on-site agent)", body.monitor_type, body.features,
        )
        cam = database.get_camera(body.serial)

    monitor  = cam.get("monitor_type", body.monitor_type)
    det      = _normalize_detection(body.detection, monitor)
    snap_b64 = body.snapshot_b64 or det.get("annotated_b64", "")

    if snap_b64:
        database.update_snapshot(body.serial, snap_b64, body.connection_mode)

    if body.presence:
        database.update_active_persons(body.serial, body.presence.get("active_count", 0))
        for v in body.presence.get("ended_visits", []):
            database.log_customer_visit(body.serial, v["dwell_seconds"])

    database.set_setting("agent_last_seen", str(int(time.time())))

    await alert_manager.broadcast({
        "type":          "snapshot",
        "camera_serial": body.serial,
        "camera_name":   cam.get("name", body.serial),
        "b64":           snap_b64,
        "person_count":  det["person_count"],
        "vehicle_count": det["vehicle_count"],
        "timestamp":     time.strftime("%H:%M:%S"),
    })

    await alert_manager.process(body.serial, cam.get("name", body.serial), det, cam)
    return {"ok": True}


@app.get("/api/agent/status")
async def agent_status():
    key  = database.ensure_agent_key()
    seen = database.get_setting("agent_last_seen", "")
    last = int(seen) if seen.isdigit() else 0
    age  = int(time.time()) - last if last else None
    return {
        "agent_key":  key,
        "last_seen":  last,
        "online":     age is not None and age < 90,
        "seconds_ago": age,
    }


@app.get("/api/system/status")
async def system_status():
    """Aggregate LIVE/DEGRADED/OFFLINE status across all cameras — the topbar
    badge uses this instead of just the raw websocket connection state, so a
    camera quietly failing (or an agent running in ISAPI fallback mode)
    actually shows up instead of a false "Live"."""
    return database.get_system_status()


@app.get("/api/presence/summary")
async def presence_summary():
    """Customers Now (live count, summed across cameras with the 'Tracking'
    feature enabled) + today's average dwell time, fed by the lightweight
    per-camera centroid tracker in ai_detector.py / the on-site agent."""
    return database.get_presence_summary()


@app.get("/api/timeline")
async def timeline(limit: int = 50):
    """Narrative event feed — alerts, staff check-in/out, and completed
    customer visits merged into one plain-language, chronological list."""
    return {"events": database.get_timeline(limit=min(limit, 200))}


def _agent_authed(x_agent_key: str) -> bool:
    return bool(x_agent_key) and x_agent_key == database.get_setting("agent_key")


# ── Staff / Face-Recognition Attendance ───────────────────────────────────────
# Enrollment photos are uploaded here from the dashboard. The on-site agent
# (which runs the face model locally) polls /api/staff/pending, computes the
# 512-d ArcFace embedding from the photo, and pushes it back via
# /api/staff/{id}/embedding — the raw photo is discarded once that happens.
# Matching happens on the agent; the cloud only ever sees a match result.

class StaffCreate(BaseModel):
    name: str
    role: str = "staff"
    face_b64: str


@app.get("/api/staff")
async def get_staff():
    return {"staff": database.get_staff_list()}


@app.post("/api/staff")
async def add_staff(body: StaffCreate):
    sid = database.add_staff(body.name, body.role, body.face_b64)
    return {"ok": True, "id": sid}


@app.delete("/api/staff/{staff_id}")
async def delete_staff(staff_id: int):
    database.delete_staff(staff_id)
    return {"ok": True}


@app.get("/api/staff/pending")
async def staff_pending(x_agent_key: str = Header(default="")):
    if not _agent_authed(x_agent_key):
        return JSONResponse({"error": "invalid agent key"}, status_code=401)
    return {"staff": database.get_pending_staff()}


@app.get("/api/staff/enrolled")
async def staff_enrolled(x_agent_key: str = Header(default="")):
    if not _agent_authed(x_agent_key):
        return JSONResponse({"error": "invalid agent key"}, status_code=401)
    return {"staff": database.get_enrolled_staff()}


class EmbeddingBody(BaseModel):
    embedding: list[float]


@app.post("/api/staff/{staff_id}/embedding")
async def set_staff_embedding(staff_id: int, body: EmbeddingBody, x_agent_key: str = Header(default="")):
    if not _agent_authed(x_agent_key):
        return JSONResponse({"error": "invalid agent key"}, status_code=401)
    database.set_staff_embedding(staff_id, json.dumps(body.embedding))
    return {"ok": True}


# ── Attendance ────────────────────────────────────────────────────────────────

class AttendanceBody(BaseModel):
    staff_id: int
    staff_name: str
    camera_serial: str
    confidence: float = 0.0


@app.post("/api/attendance/log")
async def attendance_log(body: AttendanceBody, x_agent_key: str = Header(default="")):
    if not _agent_authed(x_agent_key):
        return JSONResponse({"error": "invalid agent key"}, status_code=401)
    event_type = database.log_attendance(body.staff_id, body.staff_name, body.camera_serial, body.confidence)
    await alert_manager.broadcast({
        "type":          "attendance",
        "staff_id":      body.staff_id,
        "staff_name":    body.staff_name,
        "event_type":    event_type,
        "camera_serial": body.camera_serial,
        "time":          time.strftime("%Y-%m-%d %H:%M:%S"),
    })
    return {"ok": True, "event_type": event_type}


@app.get("/api/attendance")
async def get_attendance(
    page: int = Query(0, ge=0),
    page_size: int = Query(20, ge=1, le=100),
    staff_id: int | None = None,
):
    return database.get_attendance(page, page_size, staff_id)


@app.get("/api/attendance/summary")
async def attendance_summary():
    return {"summary": database.get_attendance_today_summary()}


# ── Bill Print Monitor ────────────────────────────────────────────────────────
# A small script (agent/print_monitor.py) runs on the billing PC and watches
# the Windows print spooler for the bill printer — no billing-software
# integration needed, works with Tally/Marg/Busy/anything that just "prints".
# If a bill is sent to print and it fails, gets stuck, or the printer is
# offline/out of paper, it posts here and you get an alert immediately.

class PrintAlertBody(BaseModel):
    printer_name: str
    document: str = ""
    reason: str


@app.post("/api/print/alert")
async def print_alert(body: PrintAlertBody, x_agent_key: str = Header(default="")):
    if not _agent_authed(x_agent_key):
        return JSONResponse({"error": "invalid agent key"}, status_code=401)
    await alert_manager.raise_custom(
        body.printer_name, f"Printer: {body.printer_name}", "print_failed", "printer",
        {"print_document": body.document, "print_reason": body.reason},
    )
    return {"ok": True}


# ── WebSocket ─────────────────────────────────────────────────────────────────

@app.websocket("/ws/alerts")
async def ws_alerts(websocket: WebSocket):
    await websocket.accept()
    queue: asyncio.Queue = asyncio.Queue()
    alert_manager.register_ws(queue)
    try:
        while True:
            event = await asyncio.wait_for(queue.get(), timeout=30)
            await websocket.send_text(json.dumps(event))
    except (WebSocketDisconnect, asyncio.TimeoutError):
        pass
    finally:
        alert_manager.unregister_ws(queue)
