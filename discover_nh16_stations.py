#!/usr/bin/env python3
"""
Discovers EVERY real EV charging station along the Chennai -> Siruvapuri Temple ->
Andhra Pradesh NH 16 corridor (Statiq + Roamed, ChargeZone/ChargeCloud + chargeMOD +
IOCL + Gentari + Charge_iN + EESL, Tata Power EZ Charge, and Jio-bp pulse).
"""

import json
import math
import os
import re
import ssl
import urllib.request
import uuid

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CORRIDOR_FILE = os.path.join(BASE_DIR, "data", "corridor.json")
STATIONS_OUT = os.path.join(BASE_DIR, "data", "nh16_real_stations.json")
JIO_TOKEN_FILE = os.path.join(BASE_DIR, "data", "jiobp_token.json")
JIO_MODELS_CACHE = os.path.join(BASE_DIR, "data", "jiobp_models_cache.json")

HIGHWAY_RADIUS_KM = 2.5
TEMPLE_RADIUS_KM = 6.0

SSL_CTX = ssl.create_default_context()
SSL_CTX.check_hostname = False
SSL_CTX.verify_mode = ssl.CERT_NONE


def haversine_m(lat1, lon1, lat2, lon2):
    R = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def point_to_segment_dist_km(plat, plng, lat1, lng1, lat2, lng2):
    avg_lat = math.radians((lat1 + lat2 + plat) / 3.0)
    kx = 111.32 * math.cos(avg_lat)
    ky = 110.57
    px, py = plng * kx, plat * ky
    x1, y1 = lng1 * kx, lat1 * ky
    x2, y2 = lng2 * kx, lat2 * ky
    dx, dy = x2 - x1, y2 - y1
    if dx == 0 and dy == 0:
        return math.hypot(px - x1, py - y1), 0.0
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy)), t


def project_onto_route(lat, lng, waypoints):
    if not (12.8 <= lat <= 16.3 and 79.4 <= lng <= 80.6):
        return 99999.0, 0.0
    best_d = 99999.0
    best_km = 0.0
    for i in range(len(waypoints) - 1):
        w1 = waypoints[i]
        if abs(lat - w1["lat"]) > 0.25 or abs(lng - w1["lng"]) > 0.25:
            continue
        w2 = waypoints[i + 1]
        d, t = point_to_segment_dist_km(lat, lng, w1["lat"], w1["lng"], w2["lat"], w2["lng"])
        if d < best_d:
            best_d = d
            best_km = w1["km"] + t * (w2["km"] - w1["km"])
    return round(best_d, 2), round(best_km, 1)


def within_corridor_bounds(dist_km, chainage_km, temple_km=37.2):
    if abs(chainage_km - temple_km) <= 12.0:
        return dist_km <= TEMPLE_RADIUS_KM
    return dist_km <= HIGHWAY_RADIUS_KM


def infer_state(km):
    # AP border (Tada) is ~KM 64 along Chennai -> Siruvapuri -> AP route
    return "Tamil Nadu" if km <= 64.0 else "Andhra Pradesh"


def infer_venue_type(name, address):
    text = f"{name} {address}".lower()
    if any(k in text for k in ["temple", "mandir", "thirukovil", "siruvapuri"]):
        return "Temple Vicinity Charger"
    if any(k in text for k in ["dhaba", "restaurant", "spicy kitchen", "food", "oasis", "midway", "cafe", "tea", "mcd", "mcdonald"]):
        return "Highway Dhaba / Food Hub"
    if any(k in text for k in ["hotel", "resort", "inn", "motel", "residency", "palace", "regency", "fortune", "marriott", "taj", "savera", "welcomhotel", "aavas", "grand"]):
        return "Transit Hotel / Stay"
    if any(k in text for k in ["iocl", "indian oil", "bpcl", "bharat petroleum", "hpcl", "hindustan petroleum", "petrol", "fuel", "pump", "jio-bp", "jiobp", "coco", "nayara", "essar", "shell", "agency", "filling"]):
        return "Fuel Outlet / Mobility Plaza"
    if any(k in text for k in ["mall", "plaza", "hub", "metro", "airport", "spr city", "paladium", "palladium", "express avenue"]):
        return "Commercial / CPO Hub"
    if any(k in text for k in ["hyundai", "kia", "mahindra", "mb#", "motors", "tyres", "automobiles"]):
        return "Auto Dealership / Fleet Hub"
    return "Local / Independent Charger"


def infer_brand(name, pin_url=""):
    pin = (pin_url or "").lower()
    nm = (name or "").lower()
    for k, brand in [
        ("chargemod", "chargeMOD"),
        ("mahindra", "Charge_iN (Mahindra)"), ("charge_in", "Charge_iN (Mahindra)"),
        ("gentari", "Gentari"),
        ("cesl", "EESL / CESL"), ("eesl", "EESL / CESL"),
        ("jiobp", "Jio-bp pulse"), ("jio-bp", "Jio-bp pulse"),
        ("chargezone", "ChargeZone"), ("tcz", "ChargeZone"),
        ("glida", "GLIDA"), ("fortum", "GLIDA"),
        ("bpcl", "BPCL e-Drive"), ("bharat petroleum", "BPCL e-Drive"), ("bp ", "BPCL e-Drive"), ("bp-", "BPCL e-Drive"),
        ("hpcl", "HPCL e-Charge"), ("hpl ", "HPCL e-Charge"), ("gmr", "HPCL e-Charge"), ("id(", "HPCL e-Charge"),
        ("iocl", "IOCL EV"), ("indianoil", "IOCL EV"), ("indian oil", "IOCL EV"),
        ("zeon", "Zeon Charging"),
        ("relux", "Relux Electric"),
        ("shell", "Shell Recharge"),
        ("goego", "goEgo Network"),
        ("kazam", "Kazam EV"),
        ("bolt", "Bolt.Earth"),
        ("tata", "Tata Power EZ Charge"),
        ("hyundai", "Hyundai EV"),
        ("kia", "Kia EV"),
        ("mercedes", "Mercedes-Benz"), ("mb#", "Mercedes-Benz"),
    ]:
        if k in pin or k in nm:
            return brand
    if "statiq" in nm or "normal+pin" in pin:
        return "Statiq"
    return "Local / Partner CPO"


def discover_statiq(waypoints, temple_km):
    print("[1/4] Scanning Statiq + Roamed Network (HPCL, BPCL, EESL, Mahindra, Gentari, Hyundai, Kia, Local)...")
    raw_map = {}
    step = max(1, len(waypoints) // 20)
    scan_pts = waypoints[::step] + [waypoints[-1]]
    for wp in scan_pts:
        dlat, dlng = 0.45, 0.45
        lat, lng = wp["lat"], wp["lng"]
        vertices = [
            [lng - dlng, lat + dlat], [lng + dlng, lat + dlat],
            [lng + dlng, lat - dlat], [lng - dlng, lat - dlat],
            [lng - dlng, lat + dlat],
        ]
        req = urllib.request.Request(
            "https://backend.statiq.co.in/station/v1/markers",
            data=json.dumps({"latitude": lat, "longitude": lng, "all_chargers": 0, "connector_id": [], "vertices": vertices}).encode("utf-8"),
            headers={"company-id": "90", "Content-Type": "application/json", "User-Agent": "Mozilla/5.0"},
        )
        try:
            with urllib.request.urlopen(req, timeout=12, context=SSL_CTX) as r:
                for s in json.loads(r.read().decode("utf-8")).get("data", {}).get("stations", []):
                    raw_map[s["station_id"]] = s
        except Exception as e:
            print(f"  Statiq scan err: {e}")

    found = []
    for sid, s in raw_map.items():
        try:
            lat, lng = float(s.get("latitude") or 0), float(s.get("longitude") or 0)
        except Exception:
            continue
        dist_km, ckm = project_onto_route(lat, lng, waypoints)
        if within_corridor_bounds(dist_km, ckm, temple_km):
            name = (s.get("station_name") or f"Statiq Hub {sid}").strip()
            addr = (s.get("address") or "").strip()
            found.append({
                "station_id": f"STQ_{sid}",
                "cpo_id": str(sid),
                "api_source": "statiq",
                "name": name,
                "cpo": infer_brand(name, s.get("map_pin_url", "")),
                "address": addr,
                "lat": lat,
                "lng": lng,
                "dist_to_route_km": dist_km,
                "chainage_km": ckm,
                "state": infer_state(ckm),
                "type": infer_venue_type(name, addr),
            })
    print(f"  -> Statiq & roamed on NH 16 corridor: {len(found)}")
    return found


def discover_tatapower(waypoints, temple_km):
    print("[2/4] Scanning Tata Power EZ Charge live India feed...")
    url = f"https://ezcharge.tatapower.com/HobsIntegration/syncRequestHandler?transid={uuid.uuid4()}&service=GET_CHARGING_STATIONS_ALL"
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/plain, */*", "Authorization": "Basic NDUzNDY5VFBMOnNhZG1wd2Q=", "User-Agent": "okhttp/4.9.3"}
    payload = {"userid": "", "latitude": "", "longitude": "", "profileid": "PUBLIC", "profileType": "PUBLIC", "filter": {"radius": "", "connector_type": "ALL", "connector_standard": [], "availability": "", "free_chargers": "", "amenities": [], "tariff_name": []}}
    found = []
    try:
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers)
        with urllib.request.urlopen(req, timeout=25, context=SSL_CTX) as r:
            all_stns = json.loads(r.read().decode("utf-8")).get("chargingStations", [])
        for s in all_stns:
            coords = s.get("coordinates") or {}
            try:
                lat, lng = float(coords.get("latitude") or 0), float(coords.get("longitude") or 0)
            except Exception:
                continue
            dist_km, ckm = project_onto_route(lat, lng, waypoints)
            if within_corridor_bounds(dist_km, ckm, temple_km):
                code = str(s.get("station_code") or s.get("id"))
                name = (s.get("station_name") or f"Tata Power {code}").strip()
                addr = ", ".join(filter(None, [s.get("address"), s.get("city"), s.get("state")]))
                found.append({
                    "station_id": f"TP_{code}",
                    "cpo_id": code,
                    "api_source": "tatapower",
                    "name": name,
                    "cpo": "Tata Power EZ Charge",
                    "address": addr,
                    "lat": lat,
                    "lng": lng,
                    "dist_to_route_km": dist_km,
                    "chainage_km": ckm,
                    "state": infer_state(ckm),
                    "type": infer_venue_type(name, addr),
                    "connector_count": int(s.get("connector_count") or 2),
                })
    except Exception as e:
        print(f"  Tata Power err: {e}")
    print(f"  -> Tata Power EZ Charge on NH 16 corridor: {len(found)}")
    return found


def discover_chargezone(waypoints, temple_km):
    print("[3/4] Scanning ChargeZone / ChargeCloud (ChargeZone, chargeMOD, IOCL, Local)...")
    API_KEY = "pk_live_3f9aB2cD4eF5gH6iJ7kL8mN9oP0qR1sT"
    found = []
    try:
        req = urllib.request.Request("https://api.chargecloud.net/v1/guest_customer/login", headers={"x-api-key": API_KEY, "User-Agent": "ChargeZone/2.3.4"})
        tok = json.loads(urllib.request.urlopen(req, timeout=10, context=SSL_CTX).read().decode("utf-8")).get("access_token")
        headers = {"User-Agent": "ChargeZone/2.3.4", "x-api-key": API_KEY, "Authorization": f"Bearer {tok}", "Content-Type": "application/json"}
        raw = {}
        queries = [
            "Chennai", "Thiruvallur", "Tiruvallur", "Ponneri", "Red Hills", "Redhills",
            "Gummidipoondi", "Tada", "Sri City", "Sullurpeta", "Naidupeta", "Gudur",
            "Manubolu", "Nellore", "Kavali", "Singarayakonda", "Tangutur", "Ongole",
            "Medarametla", "Addanki", "Martur", "Vinukonda", "Darsi", "TN", "AP", "NH16", "NH5"
        ]
        for q in queries:
            for page in (1, 2, 3):
                try:
                    rq = urllib.request.Request("https://api.chargecloud.net/v1/chargingStations/searchByName", data=json.dumps({"name": q, "limit": 100, "page": page}).encode("utf-8"), headers=headers)
                    res = json.loads(urllib.request.urlopen(rq, timeout=8, context=SSL_CTX).read().decode("utf-8")).get("results", [])
                    if not res:
                        break
                    for s in res:
                        raw[s["_id"]] = s
                except Exception:
                    break

        for sid, s in raw.items():
            loc = s.get("location") or {}
            try:
                lat, lng = float(loc.get("lat") or 0), float(loc.get("lng") or 0)
            except Exception:
                continue
            dist_km, ckm = project_onto_route(lat, lng, waypoints)
            if within_corridor_bounds(dist_km, ckm, temple_km):
                name = (s.get("name") or f"ChargeZone {sid}").strip()
                addr = (s.get("address") or "").strip()
                brand = infer_brand(name)
                if brand == "Local / Partner CPO":
                    brand = "ChargeZone" if "chargezone" in (addr + name).lower() else ("IOCL EV" if "iocl" in (addr + name).lower() or "indian oil" in (addr + name).lower() else "ChargeZone / Roamed")
                found.append({
                    "station_id": f"CZ_{sid}",
                    "cpo_id": str(sid),
                    "api_source": "chargezone",
                    "name": name,
                    "cpo": brand,
                    "address": addr,
                    "lat": lat,
                    "lng": lng,
                    "dist_to_route_km": dist_km,
                    "chainage_km": ckm,
                    "state": infer_state(ckm),
                    "type": infer_venue_type(name, addr),
                })
    except Exception as e:
        print(f"  ChargeZone err: {e}")
    print(f"  -> ChargeZone / ChargeCloud on NH 16 corridor: {len(found)}")
    return found


def discover_jiobp(waypoints, temple_km):
    print("[4/4] Checking Jio-bp pulse live feed along NH 16...")
    if not os.path.exists(JIO_TOKEN_FILE):
        print("  -> No Jio-bp token file found (add OTP via live poller if Jio-bp feed is desired).")
        return []
    try:
        td = json.load(open(JIO_TOKEN_FILE, encoding="utf-8"))
        tok = td.get("auth_Token")
        if not tok:
            return []
        hdr = {"Content-Type": "application/json", "User-Agent": "Dart/3.4 (dart:io)", "Accept": "application/json", "Accept-Encoding": "gzip", "Authorization": f"Bearer {tok}"}
        req = urllib.request.Request("https://apid.jiobppulsecharge.com/TIMaster/api/ChrgIntermediate/MBgetAllChrgLocationViewList", data=json.dumps({"connTypeIdList": [], "amenitiesIdList": [], "connStatus": "", "chargeBoxID": "", "eventNames": ""}).encode("utf-8"), headers=hdr)
        with urllib.request.urlopen(req, timeout=30, context=SSL_CTX) as r:
            raw = r.read()
            if r.headers.get("Content-Encoding") == "gzip":
                raw = gzip.decompress(raw)
            all_stns = json.loads(raw.decode("utf-8")).get("results", [])
        found = []
        for s in all_stns:
            if int(s.get("totalCount") or 0) <= 0:
                continue
            lat, lng = float(s.get("latitude") or 0), float(s.get("longitude") or 0)
            dist_km, ckm = project_onto_route(lat, lng, waypoints)
            if within_corridor_bounds(dist_km, ckm, temple_km):
                lid = str(s["locId"])
                name = (s.get("locName") or f"Jio-bp {lid}").strip()
                addr = (s.get("locAddress") or "").strip()
                found.append({
                    "station_id": f"JIO_{lid}",
                    "cpo_id": lid,
                    "api_source": "jiobp",
                    "name": name,
                    "cpo": "Jio-bp pulse",
                    "address": addr,
                    "lat": lat,
                    "lng": lng,
                    "dist_to_route_km": dist_km,
                    "chainage_km": ckm,
                    "state": infer_state(ckm),
                    "type": infer_venue_type(name, addr),
                    "connector_count": int(s["totalCount"]),
                })
        print(f"  -> Live Jio-bp hubs on NH 16: {len(found)}")
        return found
    except Exception as e:
        print(f"  -> Jio-bp token inactive/expired ({e}); proceeding with active CPOs.")
        return []


def deduplicate(all_stations):
    prio = {"chargezone": 4, "jiobp": 4, "statiq": 3, "tatapower": 2}
    kept = []
    for st in sorted(all_stations, key=lambda x: (-prio.get(x["api_source"], 0), x["dist_to_route_km"])):
        dup = False
        for k in kept:
            if haversine_m(st["lat"], st["lng"], k["lat"], k["lng"]) <= 120.0:
                dup = True
                break
        if not dup:
            kept.append(st)
    return sorted(kept, key=lambda s: (s["chainage_km"], s["dist_to_route_km"]))


def main():
    import gzip  # ensure available inside function scopes if needed
    cor = json.load(open(CORRIDOR_FILE, "r", encoding="utf-8"))
    waypoints = cor.get("route_waypoints_full") or cor.get("route_waypoints", [])
    temple_km = float((cor.get("temple_landmark") or {}).get("chainage_km") or 37.2)

    stq = discover_statiq(waypoints, temple_km)
    tp = discover_tatapower(waypoints, temple_km)
    cz = discover_chargezone(waypoints, temple_km)
    jio = discover_jiobp(waypoints, temple_km)

    merged = deduplicate(cz + stq + tp + jio)
    cpos = {}
    for s in merged:
        cpos[s["cpo"]] = cpos.get(s["cpo"], 0) + 1
    out = {"count": len(merged), "cpo_breakdown": cpos, "stations": merged}
    with open(STATIONS_OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=2, ensure_ascii=False)
    print(f"\nDONE! Saved {len(merged)} deduplicated REAL stations -> {STATIONS_OUT}")
    print("CPO breakdown:", json.dumps(cpos, indent=2))


if __name__ == "__main__":
    import gzip
    main()
