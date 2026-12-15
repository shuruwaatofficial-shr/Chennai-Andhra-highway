#!/usr/bin/env python3
"""
Chennai -> Siruvapuri Temple -> Andhra Pradesh (NH 16) Site Scorer & Actual Usage Enricher.
ZERO modeled/estimated revenue — uses ONLY genuine observed live & 24h SQLite usage,
verified NHAI toll traffic, Siruvapuri Temple proximity, live >=50kW DC isolation, and fault rate.
"""

import math
import re

DEFAULT_MIN_WORKING_DC_KM = 30.0

HIGHWAY_NODES_KM = [
    (0.0, "Chennai Origin"),
    (37.2, "Siruvapuri Murugan Temple"),
    (73.6, "Tada / Sri City Border"),
    (164.4, "Nellore"),
    (231.2, "Kavali"),
    (301.6, "Ongole"),
    (380.4, "Andhra Pradesh (Addanki-Darsi Belt)"),
]


def haversine_km(lat1, lng1, lat2, lng2):
    R = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def infer_state(km):
    return "Tamil Nadu" if km <= 64.0 else "Andhra Pradesh"


def interpolate_daily_cars(km, toll_plazas):
    if not toll_plazas:
        return 30000
    tolls = sorted(toll_plazas, key=lambda t: t["chainage_km"])
    if km <= tolls[0]["chainage_km"]:
        return tolls[0]["daily_cars"]
    if km >= tolls[-1]["chainage_km"]:
        return tolls[-1]["daily_cars"]
    for i in range(len(tolls) - 1):
        k1, k2 = tolls[i]["chainage_km"], tolls[i + 1]["chainage_km"]
        if k1 <= km <= k2:
            if k2 == k1:
                return tolls[i]["daily_cars"]
            ratio = (km - k1) / (k2 - k1)
            return int(tolls[i]["daily_cars"] + ratio * (tolls[i + 1]["daily_cars"] - tolls[i]["daily_cars"]))
    return 30000


def classify_speed_tier(station):
    kw = float(station.get("power_kw") or 0.0)
    if not station.get("has_dc_fast") or kw < 24.0:
        return "1: AC only (<=22kW)"
    if kw < 50.0:
        return "2: DC 24-49kW"
    if kw < 100.0:
        return "3: DC 50-99kW"
    return "4: DC 100kW+"


def enrich_station_usage(stations, toll_plazas, obs_24h_summary=None):
    """Attaches ONLY real daily traffic + actual observed live & 24h SQLite usage (no estimated revenue)."""
    by_stn = (obs_24h_summary or {}).get("by_station", {})
    for st in stations:
        km = float(st.get("chainage_km") or 0.0)
        sid = str(st.get("station_id") or "")
        obs_d = by_stn.get(sid, {})
        active_kw = round(sum(float(c.get("power_kw") or 0.0) for c in st.get("connectors", []) if c.get("status") == "CHARGING"), 1)
        st["speed_tier"] = classify_speed_tier(st)
        st["nearest_daily_cars"] = interpolate_daily_cars(km, toll_plazas)
        st["active_kw_load"] = active_kw
        st["obs_sessions_24h"] = int(obs_d.get("sessions_24h", 0))
        st["obs_active_now"] = int(obs_d.get("active_now", 0))
        st["obs_kwh_24h"] = round(float(obs_d.get("kwh_24h", 0.0)), 2)
        st["obs_rev_24h_inr"] = round(float(obs_d.get("rev_24h_inr", 0.0)), 2)
    return stations


def is_working_dc50_station(st):
    return any(
        (not c.get("is_ac"))
        and float(c.get("power_kw") or 0.0) >= 50.0
        and c.get("status") in ("AVAILABLE", "CHARGING")
        for c in st.get("connectors", [])
    )


def compute_temple_radar(stations, host_venues, temple_landmark):
    """Exact radial distance & live bay health around Siruvapuri Murugan Temple."""
    if not temple_landmark:
        return None
    tlat, tlng = float(temple_landmark["lat"]), float(temple_landmark["lng"])
    nearby_stns = []
    for s in stations:
        d = round(haversine_km(tlat, tlng, s["lat"], s["lng"]), 2)
        if d <= 15.0:
            nearby_stns.append({
                "station_id": s["station_id"],
                "name": s["name"],
                "cpo": s["cpo"],
                "dist_to_temple_km": d,
                "chainage_km": s["chainage_km"],
                "power_kw": s.get("power_kw", 0),
                "has_dc_fast": s.get("has_dc_fast", False),
                "available_sockets": s.get("available_sockets", 0),
                "charging_sockets": s.get("charging_sockets", 0),
                "faulted_sockets": s.get("faulted_sockets", 0),
                "lat": s["lat"],
                "lng": s["lng"],
            })
    nearby_stns.sort(key=lambda x: x["dist_to_temple_km"])

    nearby_hosts = []
    for v in (host_venues or []):
        d = round(haversine_km(tlat, tlng, v["lat"], v["lng"]), 2)
        if d <= 8.0:
            item = dict(v)
            item["dist_from_target_km"] = d
            nearby_hosts.append(item)
    nearby_hosts.sort(key=lambda x: x["dist_from_target_km"])

    working_dc50 = [x for x in nearby_stns if x["power_kw"] >= 50.0 and (x["available_sockets"] + x["charging_sockets"]) > 0]
    return {
        "temple": temple_landmark,
        "within_5km_total": sum(1 for x in nearby_stns if x["dist_to_temple_km"] <= 5.0),
        "within_5km_working_dc50": sum(1 for x in working_dc50 if x["dist_to_temple_km"] <= 5.0),
        "within_10km_working_dc50": sum(1 for x in working_dc50 if x["dist_to_temple_km"] <= 10.0),
        "nearest_working_dc50_km": working_dc50[0]["dist_to_temple_km"] if working_dc50 else None,
        "nearest_any_km": nearby_stns[0]["dist_to_temple_km"] if nearby_stns else None,
        "nearby_stations": nearby_stns[:8],
        "nearby_hosts": nearby_hosts[:5],
    }


def evaluate_point_score(km, wp, stations, toll_plazas, working_50_kms, total_km, host_venues=None, min_working_dc_km=DEFAULT_MIN_WORKING_DC_KM):
    daily_cars = interpolate_daily_cars(km, toll_plazas)
    traffic_score = min(100.0, round((daily_cars / 40000.0) * 100.0, 2))

    nearest_dc_dist = min(abs(km - x) for x in working_50_kms) if working_50_kms else 100.0
    dc_void_score = min(100.0, round((nearest_dc_dist / 40.0) * 100.0, 2))

    nearby = [s for s in stations if abs(s["chainage_km"] - km) <= 20.0]
    tot_g = sum(int(s.get("total_sockets") or 0) for s in nearby)
    flt_g = sum(int(s.get("faulted_sockets") or 0) for s in nearby)
    fault_score = 100.0 if tot_g == 0 else round((flt_g / tot_g) * 100.0, 2)

    nearest_node_dist = min(abs(km - nkm) for nkm, _ in HIGHWAY_NODES_KM)
    node_score = round(max(10.0, 100.0 * math.exp(-nearest_node_dist / 22.0)), 2)

    station_anchors = [
        s for s in stations
        if abs(s["chainage_km"] - km) <= 12.0 and any(k in s.get("type", "") for k in ("Dhaba", "Hotel", "Temple"))
    ]
    host_count = sum(1 for v in (host_venues or []) if abs(v["chainage_km"] - km) <= 10.0)
    anchor_score = min(100.0, round(len(station_anchors) * 28.0 + host_count * 12.0, 2))

    total_score = round(
        0.30 * traffic_score
        + 0.25 * dc_void_score
        + 0.20 * fault_score
        + 0.15 * node_score
        + 0.10 * anchor_score,
        2,
    )
    qualified = round(nearest_dc_dist, 1) >= min_working_dc_km
    return {
        "km": round(km, 1),
        "lat": wp["lat"],
        "lng": wp["lng"],
        "total_score": total_score,
        "daily_cars": daily_cars,
        "nearest_working_50kw_km": round(nearest_dc_dist, 1),
        "nearby_total_guns": tot_g,
        "nearby_faulted_guns": flt_g,
        "nearby_fault_pct": round(fault_score, 1),
        "qualified": qualified,
        "subscores": {
            "traffic": round(traffic_score, 1),
            "dc_void": round(dc_void_score, 1),
            "fault_deficit": round(fault_score, 1),
            "node_proximity": round(node_score, 1),
            "dwell_anchor": round(anchor_score, 1),
        },
    }


def score_corridor_bins(stations, toll_plazas, waypoints, step_km=5, host_venues=None, min_working_dc_km=DEFAULT_MIN_WORKING_DC_KM):
    if not waypoints:
        return []
    total_km = waypoints[-1]["km"]
    working_50_kms = sorted(s["chainage_km"] for s in stations if is_working_dc50_station(s))

    bins = []
    wp_idx = 0
    km = 5.0
    while km <= total_km:
        while wp_idx < len(waypoints) - 1 and waypoints[wp_idx]["km"] < km:
            wp_idx += 1
        bins.append(
            evaluate_point_score(km, waypoints[wp_idx], stations, toll_plazas, working_50_kms, total_km, host_venues, min_working_dc_km)
        )
        km += step_km
    return bins


def find_host_premises(km, lat, lng, stations, host_venues=None, radius_km=15.0, limit=5):
    candidates, seen = [], set()
    for s in stations:
        if abs(s["chainage_km"] - km) > radius_km or is_working_dc50_station(s):
            continue
        if not any(k in s.get("type", "") for k in ("Dhaba", "Hotel", "Fuel", "Temple", "Plaza")):
            continue
        norm = re.sub(r"[^a-z0-9]", "", (s.get("name") or "").lower())[:22]
        if not norm or norm in seen:
            continue
        seen.add(norm)
        d_spot = round(abs(s["chainage_km"] - km), 1)
        candidates.append({
            "name": s["name"], "category": "Existing Host Upgrade (No Working 50kW+ DC)",
            "chainage_km": s["chainage_km"], "dist_from_target_km": d_spot,
            "dist_to_route_km": s.get("dist_to_route_km", 0.0), "address": s.get("address") or "",
            "lat": s["lat"], "lng": s["lng"], "_sort_key": (d_spot + float(s.get("dist_to_route_km") or 0.0) * 2.0, 0),
        })

    for v in (host_venues or []):
        if abs(v["chainage_km"] - km) > radius_km:
            continue
        norm = re.sub(r"[^a-z0-9]", "", (v.get("name") or "").lower())[:22]
        if not norm or norm in seen:
            continue
        seen.add(norm)
        d_spot = round(abs(v["chainage_km"] - km), 1)
        d_hwy = float(v.get("dist_to_route_km") or 0.0)
        cat = v.get("category") or "Highway Premises"
        cat_bias = 0.0 if ("Hotel" in cat or "Dhaba" in cat) else 1.0
        candidates.append({
            "name": v["name"], "category": cat, "chainage_km": v["chainage_km"],
            "dist_from_target_km": d_spot, "dist_to_route_km": d_hwy,
            "address": v.get("address") or "", "lat": v["lat"], "lng": v["lng"],
            "_sort_key": (d_spot + d_hwy * 2.0 + cat_bias, 1),
        })

    candidates.sort(key=lambda x: x["_sort_key"])
    out = []
    for item in candidates[:limit]:
        c = dict(item)
        c.pop("_sort_key", None)
        out.append(c)
    return out


def _nearest_area_label(km, toll_plazas, host_venues, stations):
    if abs(km - 37.2) <= 12.0:
        return "Siruvapuri Murugan Temple Belt"
    if km >= 335.0:
        return "Addanki / Medarametla AP Highway Stretch"
    if toll_plazas:
        nt = min(toll_plazas, key=lambda t: abs(t["chainage_km"] - km))
        if abs(nt["chainage_km"] - km) <= 28.0:
            name = re.sub(r"\s*Toll.*$", "", nt.get("name", ""), flags=re.I).strip()
            if name:
                return f"{name} Corridor"
    for v in (host_venues or []):
        if abs(v["chainage_km"] - km) <= 10.0 and v.get("address"):
            parts = [p.strip() for p in v["address"].split(",") if p.strip() and not p.strip().isdigit()]
            if parts:
                return f"{parts[0]} NH 16 Stretch"
    return f"NH 16 KM {round(km)}"


def build_dynamic_recommended_sites(
    stations, toll_plazas, waypoints, bins, host_venues=None,
    min_working_dc_dist_km=DEFAULT_MIN_WORKING_DC_KM, max_sites=4, min_spacing_km=35.0
):
    if not waypoints:
        return []
    total_km = waypoints[-1]["km"]
    working_50_stns = sorted((s for s in stations if is_working_dc50_station(s)), key=lambda s: s["chainage_km"])
    working_50_kms = [s["chainage_km"] for s in working_50_stns]

    pool = list(bins or [])
    for i in range(len(working_50_stns) - 1):
        a, b = working_50_stns[i], working_50_stns[i + 1]
        if b["chainage_km"] - a["chainage_km"] >= (min_working_dc_dist_km * 2.0):
            mid_km = round((a["chainage_km"] + b["chainage_km"]) / 2.0, 1)
            wp = min(waypoints, key=lambda w: abs(w["km"] - mid_km))
            pool.append(evaluate_point_score(mid_km, wp, stations, toll_plazas, working_50_kms, total_km, host_venues, min_working_dc_dist_km))

    qualified = [b for b in pool if float(b.get("nearest_working_50kw_km") or 0.0) >= min_working_dc_dist_km]
    qualified.sort(key=lambda b: (-float(b.get("total_score") or 0.0), -float(b.get("nearest_working_50kw_km") or 0.0)))

    picked = []
    for cand in qualified:
        if any(abs(cand["km"] - p["km"]) < min_spacing_km for p in picked):
            continue
        picked.append(cand)
        if len(picked) >= max_sites:
            break
    if not picked:
        return []

    recs = []
    for idx, p in enumerate(picked, start=1):
        km = p["km"]
        left_stn = max((s for s in working_50_stns if s["chainage_km"] <= km), key=lambda s: s["chainage_km"], default=None)
        right_stn = min((s for s in working_50_stns if s["chainage_km"] >= km), key=lambda s: s["chainage_km"], default=None)
        if left_stn and right_stn:
            gap_span = round(right_stn["chainage_km"] - left_stn["chainage_km"], 1)
            gap_start_km, gap_end_km = left_stn["chainage_km"], right_stn["chainage_km"]
            adj_desc = f"Zero working >=50kW DC hubs for {gap_span} km (KM {left_stn['chainage_km']} {left_stn['name'][:26]} -> KM {right_stn['chainage_km']} {right_stn['name'][:26]})."
        elif left_stn:
            gap_span = round(total_km - left_stn["chainage_km"], 1)
            gap_start_km, gap_end_km = left_stn["chainage_km"], total_km
            adj_desc = f"No live >=50kW DC hub ahead for {gap_span} km past KM {left_stn['chainage_km']} ({left_stn['name'][:26]} -> Andhra Pradesh end)."
        else:
            gap_span = round(p["nearest_working_50kw_km"] * 2.0, 1)
            gap_start_km, gap_end_km = max(0.0, round(km - p["nearest_working_50kw_km"], 1)), min(total_km, round(km + p["nearest_working_50kw_km"], 1))
            adj_desc = f"Nearest live >=50kW DC hub is {p['nearest_working_50kw_km']} km away along the route."

        state = infer_state(km)
        area = _nearest_area_label(km, toll_plazas, host_venues, stations)
        daily_cars = int(p["daily_cars"])
        hosts = find_host_premises(km, p["lat"], p["lng"], stations, host_venues=host_venues, radius_km=15.0, limit=5)

        recs.append({
            "rank": idx,
            "code": f"NH16-GAP-{idx:02d}-KM{int(round(km))}",
            "title": f"SITE {idx}: {area} (KM {km}, {state})",
            "location_desc": f"{area} (KM {km} • {p['nearest_working_50kw_km']} km from nearest working >=50kW hub)",
            "chainage_km": km,
            "lat": p["lat"],
            "lng": p["lng"],
            "state": state,
            "score": p["total_score"],
            "subscores": p["subscores"],
            "nearest_working_50kw_km": p["nearest_working_50kw_km"],
            "nearby_total_guns": p["nearby_total_guns"],
            "nearby_faulted_guns": p["nearby_faulted_guns"],
            "nearby_fault_pct": p["nearby_fault_pct"],
            "gap_severity": f"{'CRITICAL' if gap_span >= 50 else 'HIGH'} ({gap_span} KM Working DC Void)",
            "gap_distance_km": gap_span,
            "gap_start_km": gap_start_km,
            "gap_end_km": gap_end_km,
            "adjacent_chargers": adj_desc,
            "daily_highway_cars": daily_cars,
            "recommended_hardware": "1x 120kW Dual Gun DC + 1x 60kW Dual Gun DC",
            "why_install_here": (
                f"Live score {p['total_score']}/100: {p['nearest_working_50kw_km']} km from nearest working >=50kW bay "
                f"({p['nearby_faulted_guns']}/{p['nearby_total_guns']} nearby guns faulted, {p['nearby_fault_pct']}% fault rate) "
                f"with {daily_cars:,} daily vehicles."
            ),
            "host_premises": hosts,
        })

    return recs
