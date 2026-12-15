#!/usr/bin/env python3
"""
Builds data/corridor.json for the Chennai -> Siruvapuri Temple -> Andhra Pradesh
NH 16 local EV corridor tracker (strictly using real OSRM road geometry & NHAI toll coords).
"""

import json
import math
import os
import subprocess

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
os.makedirs(DATA_DIR, exist_ok=True)
CORRIDOR_OUT = os.path.join(DATA_DIR, "corridor.json")

TEMPLE_LAT = 13.321201
TEMPLE_LNG = 80.119116


def hav_km(a1, o1, a2, o2):
    p1, p2 = math.radians(a1), math.radians(a2)
    return 12742.0 * math.asin(
        math.sqrt(
            math.sin(math.radians(a2 - a1) / 2.0) ** 2
            + math.cos(p1) * math.cos(p2) * math.sin(math.radians(o2 - o1) / 2.0) ** 2
        )
    )


def main():
    osrm_url = (
        f"http://router.project-osrm.org/route/v1/driving/"
        f"80.2707,13.0827;{TEMPLE_LNG},{TEMPLE_LAT};79.7400,15.9129"
        f"?overview=full&geometries=geojson"
    )
    od = json.loads(subprocess.check_output(["curl", "-s", osrm_url]).decode("utf-8"))
    coords = od["routes"][0]["geometry"]["coordinates"]

    full_wps = []
    km = 0.0
    for i, c in enumerate(coords):
        if i > 0:
            km += hav_km(coords[i - 1][1], coords[i - 1][0], c[1], c[0])
        full_wps.append({"lat": round(c[1], 6), "lng": round(c[0], 6), "km": round(km, 2)})

    # Downsample slightly for fast browser rendering while preserving full route fidelity
    wps = full_wps[::4]
    if wps[-1] != full_wps[-1]:
        wps.append(full_wps[-1])
    total_km = round(full_wps[-1]["km"], 1)

    def project(lat, lng):
        best_d, best_km = 9999.0, 0.0
        for w in full_wps[::2]:
            d = hav_km(lat, lng, w["lat"], w["lng"])
            if d < best_d:
                best_d, best_km = d, w["km"]
        return round(best_d, 2), round(best_km, 1)

    t_dist, t_km = project(TEMPLE_LAT, TEMPLE_LNG)
    temple_landmark = {
        "name": "Arulmigu Balasubramaniya Swamy Thirukovil (Siruvapuri Murugan Temple)",
        "short_name": "Siruvapuri Temple",
        "address": "Siruvapuri Rd from NH 16/NH 5, Chinnambedu, Tamil Nadu 601206",
        "lat": TEMPLE_LAT,
        "lng": TEMPLE_LNG,
        "chainage_km": t_km,
        "dist_to_route_km": t_dist,
    }

    tolls_seed = [
        ("T01", "Nallur Toll Plaza (Chennai Outer)", 13.21761, 80.16921, "Tamil Nadu", 38000, 55, "NHAI / RaajMarg Infra InvIT (Verified AADT ~38,000 veh/d)"),
        ("T02", "Sullurpeta Toll Plaza", 13.74500, 79.99097, "Andhra Pradesh", 31500, 75, "NHAI / Swarna Tollway Pvt Ltd"),
        ("T03", "Budanam Toll Plaza (Gudur)", 14.05987, 79.89439, "Andhra Pradesh", 28400, 75, "NHAI / Swarna Tollway Pvt Ltd"),
        ("T04", "Venkatachalam Toll Plaza (Nellore)", 14.32375, 79.92242, "Andhra Pradesh", 34200, 80, "NHAI / Swarna Tollway Pvt Ltd"),
        ("T05", "Musunuru Toll Plaza (Kavali)", 14.85785, 79.98753, "Andhra Pradesh", 29600, 85, "NHAI / KNEL"),
        ("T06", "Tangutur Toll Plaza (Ongole)", 15.49752, 80.05318, "Andhra Pradesh", 31800, 90, "NHAI / KNEL"),
    ]
    toll_plazas = []
    for tid, nm, la, lo, st, cars, fee, op in tolls_seed:
        d, ckm = project(la, lo)
        toll_plazas.append({
            "id": tid,
            "name": nm,
            "lat": la,
            "lng": lo,
            "chainage_km": ckm,
            "dist_to_route_km": d,
            "state": st,
            "daily_cars": cars,
            "fee_inr": fee,
            "operator": op,
        })

    corridor = {
        "corridor": {
            "name": "Chennai — Siruvapuri Temple — Andhra Pradesh",
            "highway": "NH 16",
            "total_length_km": total_km,
            "origin": "Chennai, Tamil Nadu",
            "via": "Siruvapuri Murugan Temple (KM " + str(t_km) + ")",
            "destination": "Andhra Pradesh (via Nellore & Ongole)",
        },
        "temple_landmark": temple_landmark,
        "route_waypoints": wps,
        "route_waypoints_full": full_wps,
        "toll_plazas": toll_plazas,
        "recommended_sites": [],
        "data_sources": [
            {"name": "Statiq + Roamed Grid", "scope": "Statiq, HPCL, BPCL, EESL, GLIDA, Kia, Hyundai, local hubs", "cadence": "Live every 25s"},
            {"name": "Tata Power EZ Charge", "scope": "Direct ezcharge.tatapower.com India batch feed", "cadence": "Live every 90s"},
            {"name": "ChargeZone / ChargeCloud", "scope": "ChargeZone, chargeMOD, IOCL EV, Gentari, Charge_iN", "cadence": "Live rolling 16/cycle"},
            {"name": "Jio-bp pulse (GOBP)", "scope": "TIMaster API (awaiting OTP if local token expired)", "cadence": "Rolling 36/cycle"},
            {"name": "NHAI Traffic Baseline", "scope": "Nallur, Sullurpeta, Budanam, Venkatachalam, Musunuru, Tangutur", "cadence": "24h TIS check + baseline"},
        ],
        "vehicle_tiers": [],
    }

    with open(CORRIDOR_OUT, "w", encoding="utf-8") as f:
        json.dump(corridor, f, indent=2, ensure_ascii=False)
    print(f"Saved corridor -> {CORRIDOR_OUT} ({total_km} km, {len(wps)} display wps, {len(toll_plazas)} tolls, Temple @ KM {t_km})")


if __name__ == "__main__":
    main()
