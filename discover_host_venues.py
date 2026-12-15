#!/usr/bin/env python3
"""
Builds data/nh16_host_venues.json: highway Hotels, Resorts, Dhabas & Fuel Pumps
within <= 1.5 km off Chennai -> Siruvapuri -> Andhra Pradesh NH 16 corridor (and <= 5 km around Siruvapuri Temple).
"""

import json
import math
import os
import re
import ssl
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CORRIDOR_FILE = os.path.join(BASE_DIR, "data", "corridor.json")
OUT_FILE = os.path.join(BASE_DIR, "data", "nh16_host_venues.json")

SSL_CTX = ssl.create_default_context()
SSL_CTX.check_hostname = False
SSL_CTX.verify_mode = ssl.CERT_NONE

BAD_KW = re.compile(
    r"(online|seva|csc|digital|studio|internet|recharge|grahak|xerox|emitra|"
    r"kirana|pan shop|panipuri|mobile|hardware|medical|tailor|coaching|"
    r"school|college|hospital|clinic|temple|mandir|masjid|bank|atm\b)",
    re.I,
)
GOOD_FOOD_KW = re.compile(
    r"(dhaba|hotel|motel|resort|inn|palace|bhojanalay|family|plaza|food|"
    r"restaurant|cafe|kitchen|highway|vatika|lawn|suites|retreat|midway|mess|bhavan|bhawan)",
    re.I,
)


def haversine_km(lat1, lng1, lat2, lng2):
    R = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def project_onto_route(lat, lng, waypoints):
    best_d, best_km = 9999.0, 0.0
    for wp in waypoints:
        d = haversine_km(lat, lng, wp["lat"], wp["lng"])
        if d < best_d:
            best_d, best_km = d, wp["km"]
    return round(best_d, 2), round(best_km, 1)


def query_tile(wp):
    results = []
    queries = [
        ("Hotel,Motel,Resort", "", "Hotel / Resort"),
        ("Gas Station", "", "Fuel Pump / Plaza"),
        ("Restaurant", "Dhaba", "Highway Dhaba / Restaurant"),
        ("Restaurant", "Hotel", "Hotel / Highway Dining"),
    ]
    for cat, q, label in queries:
        params = {
            "f": "json", "category": cat, "location": f"{wp['lng']},{wp['lat']}",
            "distance": 15000, "maxLocations": 25, "outFields": "PlaceName,Place_addr,Type,Phone",
        }
        if q:
            params["singleLine"] = q
        url = f"https://geocode.arcgis.com/arcgis/rest/services/World/GeocodeServer/findAddressCandidates?{urllib.parse.urlencode(params)}"
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=12, context=SSL_CTX) as r:
                cands = json.loads(r.read().decode("utf-8")).get("candidates", [])
            for c in cands:
                attrs = c.get("attributes") or {}
                name = (attrs.get("PlaceName") or "").strip()
                if not name or len(name) < 3 or BAD_KW.search(name):
                    continue
                if cat == "Restaurant" and not GOOD_FOOD_KW.search(name):
                    continue
                loc = c.get("location") or {}
                lat, lng = float(loc.get("y") or 0), float(loc.get("x") or 0)
                if not (12.8 <= lat <= 16.3 and 79.4 <= lng <= 80.6):
                    continue
                results.append({
                    "name": name, "category": label, "raw_type": attrs.get("Type") or cat,
                    "address": (attrs.get("Place_addr") or "").strip(), "lat": round(lat, 6), "lng": round(lng, 6),
                })
        except Exception:
            pass
    return results


def main():
    corridor = json.load(open(CORRIDOR_FILE, "r", encoding="utf-8"))
    waypoints = corridor.get("route_waypoints", [])
    temple_km = float((corridor.get("temple_landmark") or {}).get("chainage_km") or 37.2)

    sampled = []
    next_km = 0.0
    for wp in waypoints:
        if wp["km"] >= next_km:
            sampled.append(wp)
            next_km = wp["km"] + 18.0

    print(f"Scanning {len(sampled)} NH 16 tiles for host venues...")
    raw = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = [pool.submit(query_tile, wp) for wp in sampled]
        for f in as_completed(futs):
            raw.extend(f.result())

    dedup = {}
    for v in raw:
        d_km, km = project_onto_route(v["lat"], v["lng"], waypoints[::2])
        lim = 5.0 if abs(km - temple_km) <= 12.0 else 1.5
        if d_km > lim:
            continue
        key = (re.sub(r"[^a-z0-9]", "", v["name"].lower())[:20], round(km, 0))
        if key not in dedup or d_km < dedup[key]["dist_to_route_km"]:
            v["chainage_km"] = km
            v["dist_to_route_km"] = d_km
            dedup[key] = v

    venues = sorted(dedup.values(), key=lambda x: (x["chainage_km"], x["dist_to_route_km"]))
    with open(OUT_FILE, "w", encoding="utf-8") as f:
        json.dump({"count": len(venues), "venues": venues}, f, indent=2, ensure_ascii=False)
    print(f"Saved {len(venues)} verified NH 16 host venues -> {OUT_FILE}")


if __name__ == "__main__":
    main()
