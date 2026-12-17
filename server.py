#!/usr/bin/env python3
"""
Chennai -> Siruvapuri Temple -> Andhra Pradesh Localhost EV Server (port 8092)
100% Real-Time Telemetry + Actual Observed Usage + Daily NHAI Traffic (No estimated revenue).
"""

import gzip
import json
import logging
import os
import threading
import time
import urllib.parse
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import nh16_poller
import site_scorer

PORT = int(os.environ.get("PORT", 8092))
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CORRIDOR_FILE = os.path.join(BASE_DIR, "data", "corridor.json")
STATIONS_FILE = os.path.join(BASE_DIR, "data", "nh16_real_stations.json")
TELEMETRY_FILE = os.path.join(BASE_DIR, "data", "live_telemetry.json")
HOST_VENUES_FILE = os.path.join(BASE_DIR, "data", "nh16_host_venues.json")

POLL_INTERVAL_SECONDS = 25
TOLL_SYNC_INTERVAL_SECONDS = 86400

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

state_lock = threading.Lock()
corridor_base = {}
latest_telemetry = {}
latest_scored_bins = []
latest_recommended_sites = []
latest_observed_stats = {}
latest_temple_radar = {}
stations_master = []
host_venues_master = []
last_toll_sync_epoch = 0.0

STATIC_STATION_KEYS = frozenset({
    "station_id", "cpo_id", "api_source", "name", "cpo", "address",
    "lat", "lng", "dist_to_nh16_km", "dist_to_nh19_km", "chainage_km", "state",
    "type", "speed_tier", "connector_count", "telemetry_mode", "source",
})

def _build_station_deltas(stations):
    deltas = {}
    for st in stations:
        sid = st.get("station_id")
        if sid:
            deltas[sid] = {k: v for k, v in st.items() if k not in STATIC_STATION_KEYS}
    return deltas

def _build_sync_meta(telem):
    return {
        "charger_poll_cadence": f"Live every {POLL_INTERVAL_SECONDS}s",
        "last_charger_poll": telem.get("display_time", "Initializing..."),
        "cycle_seconds": telem.get("cycle_seconds", 0),
        "toll_sync": telem.get("toll_sync", {"cadence": "Every 24 hours"}),
    }


def enrich_payload(telem):
    tolls = corridor_base.get("toll_plazas", [])
    waypoints = corridor_base.get("route_waypoints", [])
    temple = corridor_base.get("temple_landmark")
    stns = telem.get("stations") or [dict(s) for s in stations_master]
    obs_stats = nh16_poller.get_24h_observed_stats()
    site_scorer.enrich_station_usage(stns, tolls, obs_stats)
    bins = site_scorer.score_corridor_bins(stns, tolls, waypoints, step_km=5, host_venues=host_venues_master)
    recs = site_scorer.build_dynamic_recommended_sites(stns, tolls, waypoints, bins, host_venues=host_venues_master)
    temple_radar = site_scorer.compute_temple_radar(stns, host_venues_master, temple)
    telem["stations"] = stns
    return telem, bins, recs, obs_stats, temple_radar


def load_initial_files():
    global corridor_base, stations_master, host_venues_master
    global latest_telemetry, latest_scored_bins, latest_recommended_sites, latest_observed_stats, latest_temple_radar

    with open(CORRIDOR_FILE, "r", encoding="utf-8") as f:
        corridor_base = json.load(f)
        corridor_base.pop("route_waypoints_full", None)
    with open(STATIONS_FILE, "r", encoding="utf-8") as f:
        stations_master = json.load(f).get("stations", [])
    if os.path.exists(HOST_VENUES_FILE):
        try:
            host_venues_master = json.load(open(HOST_VENUES_FILE, "r", encoding="utf-8")).get("venues", [])
        except Exception:
            host_venues_master = []

    nh16_poller.seed_last_known_caches()
    if os.path.exists(TELEMETRY_FILE):
        try:
            telem = json.load(open(TELEMETRY_FILE, "r", encoding="utf-8"))
        except Exception:
            telem = {"stations": [dict(s) for s in stations_master], "active_sessions": [], "recent_completed_sessions": [], "metrics": {}}
    else:
        telem = {"stations": [dict(s) for s in stations_master], "active_sessions": [], "recent_completed_sessions": [], "metrics": {}}

    latest_telemetry, latest_scored_bins, latest_recommended_sites, latest_observed_stats, latest_temple_radar = enrich_payload(telem)


tata_cache_shared = {}
tata_lock = threading.Lock()


def tatapower_bg_loop():
    global tata_cache_shared
    while True:
        try:
            fresh_tp = nh16_poller.fetch_tatapower_batch()
            if fresh_tp:
                with tata_lock:
                    tata_cache_shared = fresh_tp
        except Exception:
            pass
        time.sleep(90)


def charger_polling_loop():
    global latest_telemetry, latest_scored_bins, latest_recommended_sites, latest_observed_stats, latest_temple_radar, last_toll_sync_epoch
    nh16_poller.init_db()
    nh16_poller.seed_last_known_caches()
    threading.Thread(target=tatapower_bg_loop, daemon=True).start()
    last_toll_sync_epoch = time.time() - TOLL_SYNC_INTERVAL_SECONDS

    while True:
        try:
            now = time.time()
            if now - last_toll_sync_epoch >= TOLL_SYNC_INTERVAL_SECONDS:
                threading.Thread(target=nh16_poller.check_nhai_tis_daily, daemon=True).start()
                last_toll_sync_epoch = now

            with tata_lock:
                tp_snap = dict(tata_cache_shared)

            res = nh16_poller.poll_once(stations_master, tata_cache=tp_snap if tp_snap else None, poll_chargezone=True)
            enriched_res, bins, recs, obs_stats, temple_radar = enrich_payload(res)
            with state_lock:
                latest_telemetry = enriched_res
                latest_scored_bins = bins
                latest_recommended_sites = recs
                latest_observed_stats = obs_stats
                latest_temple_radar = temple_radar

            m = enriched_res["metrics"]
            logging.info(
                f"[{enriched_res['display_time']}] Cycle {enriched_res['cycle_seconds']}s | "
                f"Stations: {m['total_stations']} | Guns: {m['total_guns']} | "
                f"Charging: {m['active_charging']} ({m['active_kw_load']} kW) | Avl: {m['available_guns']} | Flt: {m['faulted_guns']}"
            )
        except Exception as e:
            logging.error(f"Telemetry loop error: {e}")

        time.sleep(POLL_INTERVAL_SECONDS)


class CorridorHTTPHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=BASE_DIR, **kwargs)

    def log_message(self, format, *args):
        pass

    def do_HEAD(self):
        if self.path.split("?")[0] == "/healthz":
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return
        return super().do_HEAD()

    def do_GET(self):
        path_only = self.path.split("?")[0]

        if path_only == "/healthz":
            self._serve_json({"status": "ok", "corridor": "chennai-ap-nh16", "stations": len(stations_master), "port": PORT})
            return

        if path_only in ("/api/corridor", "/api/corridor/"):
            with state_lock:
                payload = dict(corridor_base)
                telem = dict(latest_telemetry) if latest_telemetry else {}
                bins = list(latest_scored_bins)
                recs = list(latest_recommended_sites)
                obs = dict(latest_observed_stats)
                tradar = dict(latest_temple_radar)
            payload["charging_stations"] = telem.get("stations", stations_master)
            payload["telemetry_metrics"] = telem.get("metrics", {})
            payload["active_sessions"] = telem.get("active_sessions", [])
            payload["recent_completed_sessions"] = telem.get("recent_completed_sessions", [])
            payload["scored_corridor_bins"] = bins
            payload["recommended_sites"] = recs
            payload["actual_usage_24h"] = {k: v for k, v in obs.items() if k != "by_station"}
            payload["temple_radar"] = tradar
            payload["sync_metadata"] = _build_sync_meta(telem)
            self._serve_json(payload)
            return

        if path_only in ("/api/corridor_delta", "/api/corridor_delta/"):
            with state_lock:
                telem = dict(latest_telemetry) if latest_telemetry else {}
                bins = list(latest_scored_bins)
                recs = list(latest_recommended_sites)
                obs = dict(latest_observed_stats)
                tradar = dict(latest_temple_radar)
            self._serve_json({
                "station_updates": _build_station_deltas(telem.get("stations", stations_master)),
                "telemetry_metrics": telem.get("metrics", {}),
                "active_sessions": telem.get("active_sessions", []),
                "recent_completed_sessions": telem.get("recent_completed_sessions", []),
                "scored_corridor_bins": bins,
                "recommended_sites": recs,
                "actual_usage_24h": {k: v for k, v in obs.items() if k != "by_station"},
                "temple_radar": tradar,
                "sync_metadata": _build_sync_meta(telem),
            })
            return

        if path_only == "/api/live_sessions":
            with state_lock:
                telem = dict(latest_telemetry) if latest_telemetry else {}
                obs = dict(latest_observed_stats)
            self._serve_json({
                "timestamp": telem.get("timestamp"),
                "display_time": telem.get("display_time"),
                "poll_cadence_seconds": POLL_INTERVAL_SECONDS,
                "metrics": telem.get("metrics", {}),
                "actual_usage_24h": {k: v for k, v in obs.items() if k != "by_station"},
                "count": len(telem.get("active_sessions", [])),
                "sessions": telem.get("active_sessions", []),
                "recent_completed_sessions": telem.get("recent_completed_sessions", []),
            })
            return

        if path_only.startswith("/api/station_history/"):
            sid = urllib.parse.unquote(path_only.split("/api/station_history/", 1)[1]).strip("/")
            self._serve_json(nh16_poller.get_station_24h_history(sid))
            return

        if path_only == "/api/recommendations":
            with state_lock:
                recs = list(latest_recommended_sites)
            self._serve_json(recs)
            return

        if path_only == "/api/host_venues":
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            try:
                km = float(qs.get("km", [0])[0])
            except Exception:
                km = 0.0
            try:
                radius = float(qs.get("radius", [15])[0])
            except Exception:
                radius = 15.0
            with state_lock:
                stns = latest_telemetry.get("stations", stations_master) if latest_telemetry else stations_master
            wps = corridor_base.get("route_waypoints", [])
            wp = min(wps, key=lambda w: abs(w["km"] - km)) if wps else {"lat": 0.0, "lng": 0.0}
            venues = site_scorer.find_host_premises(km, wp["lat"], wp["lng"], stns, host_venues=host_venues_master, radius_km=radius, limit=8)
            self._serve_json({"km": km, "radius_km": radius, "venues": venues})
            return

        if path_only == "/api/sync":
            global last_toll_sync_epoch
            toll_res = nh16_poller.check_nhai_tis_daily()
            last_toll_sync_epoch = time.time()
            self._serve_json({"toll_sync": toll_res, "charger_poll_cadence_seconds": POLL_INTERVAL_SECONDS})
            return

        if path_only in ("/", "/index.html"):
            idx_path = os.path.join(BASE_DIR, "index.html")
            if os.path.exists(idx_path):
                with open(idx_path, "rb") as f:
                    self._serve_bytes(f.read(), "text/html; charset=utf-8")
                return

        super().do_GET()

    def _serve_bytes(self, body, content_type, status=200):
        accept = self.headers.get("Accept-Encoding", "").lower()
        use_gz = "gzip" in accept and len(body) >= 512
        out = gzip.compress(body, compresslevel=6) if use_gz else body
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        if use_gz:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def _serve_json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self._serve_bytes(body, "application/json; charset=utf-8", status=status)


def main():
    load_initial_files()
    t = threading.Thread(target=charger_polling_loop, daemon=True)
    t.start()
    server = ThreadingHTTPServer(("0.0.0.0", PORT), CorridorHTTPHandler)
    logging.info(f"Chennai -> Siruvapuri Temple -> Andhra Pradesh NH 16 Local Server running on http://localhost:{PORT}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
