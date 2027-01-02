"""
Lightweight centroid-based person tracker for "Customers Now" + dwell time.

This is NOT a re-identification system — no embeddings, no appearance
matching, just nearest-centroid across consecutive scans. Good enough to
turn "how many people are in this frame" into "how long has each person
been continuously in view," at the scan intervals this agent runs at
(a few seconds, not real-time video).

Honest limitations, by design (no paid tracking service, no extra deps):
  - A track resets if a person leaves the frame and comes back later —
    that counts as TWO visits, not one returning customer.
  - At a slow scan_interval, a person moving quickly between scans can
    exceed the match distance and get a new track ID instead of being
    followed — dwell times are an approximation, not exact.
  - Per-camera only: the same physical person seen by two cameras counts
    as two separate "customers" — there's no cross-camera identity.
"""
import time


class PersonTracker:
    def __init__(self, max_distance=0.25, max_missed=3):
        """max_distance: how far (as a fraction of the 0-1 normalized frame)
        a centroid can move between scans and still count as the same
        person. max_missed: how many consecutive scans a track can go
        undetected before it's considered ended (person left)."""
        self.max_distance = max_distance
        self.max_missed   = max_missed
        self._tracks  = {}   # track_id -> {cx, cy, first_seen, last_seen, missed}
        self._next_id = 1

    def update(self, centroids):
        """centroids: list of (cx, cy) in normalized 0-1 frame coordinates,
        one per detected person this scan.
        Returns (active_count, ended_visits) where ended_visits is a list
        of {"dwell_seconds": float} for tracks that just expired."""
        now = time.time()
        unmatched = list(range(len(centroids)))
        ended = []

        for tid, tr in list(self._tracks.items()):
            best_i, best_d = None, self.max_distance
            for i in unmatched:
                cx, cy = centroids[i]
                d = ((cx - tr["cx"]) ** 2 + (cy - tr["cy"]) ** 2) ** 0.5
                if d < best_d:
                    best_i, best_d = i, d
            if best_i is not None:
                cx, cy = centroids[best_i]
                tr["cx"], tr["cy"], tr["last_seen"], tr["missed"] = cx, cy, now, 0
                unmatched.remove(best_i)
            else:
                tr["missed"] += 1
                if tr["missed"] > self.max_missed:
                    ended.append({"dwell_seconds": round(tr["last_seen"] - tr["first_seen"], 1)})
                    del self._tracks[tid]

        for i in unmatched:
            cx, cy = centroids[i]
            self._tracks[self._next_id] = {"cx": cx, "cy": cy, "first_seen": now, "last_seen": now, "missed": 0}
            self._next_id += 1

        return len(self._tracks), ended
