"""
Hikvision ISAPI HTTP snapshot client — fallback capture path for the on-site
agent.

When a camera's RTSP stream drops (network hiccup, DVR reboot, stream limit
hit) the agent doesn't have to sit there showing nothing until RTSP comes
back. Hikvision DVRs/cameras also expose a plain HTTP snapshot endpoint:

    http://<ip>/ISAPI/Streaming/channels/<channel>/picture

protected by HTTP Digest (older firmware) or Basic auth (newer firmware).
This module fetches a single JPEG frame over that endpoint and decodes it
into the same BGR numpy array shape cv2.VideoCapture frames use, so the
rest of the pipeline (YOLO detection, zone checks, annotation) doesn't need
to know which path the frame came from.

This is meant as a DEGRADED-mode fallback, not a replacement for RTSP — an
HTTP snapshot poll is far heavier per-frame than a kept-open RTSP stream,
and won't deliver genuinely live video, just "freshest available frame."
"""
import cv2
import numpy as np
import requests
from requests.auth import HTTPDigestAuth, HTTPBasicAuth


def capture_isapi_frame(url: str, user: str, password: str, timeout: float = 8.0):
    """Returns a BGR numpy frame (same shape as a cv2.VideoCapture read), or
    None on any failure. Tries Digest auth first (most Hikvision firmware),
    falls back to Basic if the camera rejects Digest."""
    for auth in (HTTPDigestAuth(user, password), HTTPBasicAuth(user, password)):
        try:
            r = requests.get(url, auth=auth, timeout=timeout)
            if r.status_code == 401:
                continue  # try the other auth scheme
            r.raise_for_status()
            arr = np.frombuffer(r.content, dtype=np.uint8)
            frame = cv2.imdecode(arr, cv2.IMREAD_COLOR)
            if frame is not None:
                return frame
        except Exception:
            continue
    return None


def derive_isapi_url(rtsp_url: str, channel: int | None = None) -> str | None:
    """Best-effort: build the ISAPI snapshot URL from a Hikvision RTSP URL,
    e.g. rtsp://admin:pass@192.168.31.36:554/Streaming/Channels/101
      -> http://192.168.31.36/ISAPI/Streaming/channels/101/picture
    Returns None if the RTSP URL doesn't look like a Hikvision channel path —
    callers should fall back to an explicitly configured isapi_url instead."""
    import re
    m = re.match(r"rtsp://(?:[^@]+@)?([^:/]+)(?::\d+)?/Streaming/Channels/(\d+)", rtsp_url)
    if not m:
        return None
    host, ch = m.group(1), m.group(2)
    return f"http://{host}/ISAPI/Streaming/channels/{ch}/picture"


def parse_rtsp_credentials(rtsp_url: str) -> tuple[str, str]:
    """Extracts (username, password) from rtsp://user:pass@host/... so ISAPI
    can reuse the same credentials when isapi_user/isapi_pass aren't given."""
    import re
    m = re.match(r"rtsp://([^:@]+):([^@]+)@", rtsp_url)
    if m:
        return m.group(1), m.group(2)
    return "admin", ""
