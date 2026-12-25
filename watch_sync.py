import re
import secrets
import xml.etree.ElementTree as ET
from datetime import datetime
import pandas as pd


def make_sync_token() -> str:
    return secrets.token_urlsafe(12)


def _haversine_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    from math import radians, sin, cos, sqrt, atan2
    r_mi = 3958.8
    dlat = radians(lat2 - lat1)
    dlon = radians(lon2 - lon1)
    a = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2) ** 2
    return r_mi * 2 * atan2(sqrt(a), sqrt(1 - a))


def parse_gpx_run(file_bytes: bytes, fallback_title: str = "Watch Run") -> dict:
    root = ET.fromstring(file_bytes)
    ns_strip = lambda tag: tag.split("}")[-1] if "}" in tag else tag

    title = fallback_title
    pts = []
    times = []
    for elem in root.iter():
        t = ns_strip(elem.tag)
        if t == "name" and elem.text and title == fallback_title:
            title = elem.text.strip()
        elif t == "trkpt":
            try:
                lat = float(elem.attrib["lat"])
                lon = float(elem.attrib["lon"])
                pts.append((lat, lon))
            except Exception:
                pass
            for ch in elem:
                if ns_strip(ch.tag) == "time" and ch.text:
                    try:
                        times.append(datetime.fromisoformat(ch.text.replace("Z", "+00:00")))
                    except Exception:
                        pass

    dist_mi = 0.0
    for i in range(1, len(pts)):
        dist_mi += _haversine_miles(pts[i - 1][0], pts[i - 1][1], pts[i][0], pts[i][1])

    dur_min = 30.0
    run_date = datetime.utcnow().date().isoformat()
    if times:
        run_date = times[0].date().isoformat()
        if len(times) >= 2:
            dur_min = max(1.0, (times[-1] - times[0]).total_seconds() / 60.0)

    return {
        "title": title,
        "distance_mi": round(dist_mi, 2),
        "duration_min": round(dur_min, 1),
        "run_date": run_date,
        "run_type": "Easy",
    }


def parse_tcx_run(file_bytes: bytes, fallback_title: str = "Garmin Run") -> dict:
    root = ET.fromstring(file_bytes)
    ns_strip = lambda tag: tag.split("}")[-1] if "}" in tag else tag

    total_m = 0.0
    total_sec = 0.0
    run_date = datetime.utcnow().date().isoformat()
    for elem in root.iter():
        t = ns_strip(elem.tag)
        if t == "Id" and elem.text and len(elem.text) >= 10:
            run_date = elem.text[:10]
        elif t == "Lap":
            for ch in elem:
                ct = ns_strip(ch.tag)
                if ct == "TotalTimeSeconds" and ch.text:
                    try:
                        total_sec += float(ch.text)
                    except Exception:
                        pass
                elif ct == "DistanceMeters" and ch.text:
                    try:
                        total_m += float(ch.text)
                    except Exception:
                        pass

    return {
        "title": fallback_title,
        "distance_mi": round(total_m / 1609.34, 2),
        "duration_min": round(max(1.0, total_sec / 60.0), 1),
        "run_date": run_date,
        "run_type": "Easy",
    }


def parse_garmin_csv(uploaded_file) -> list[dict]:
    df = pd.read_csv(uploaded_file)
    runs = []
    for _, row in df.iterrows():
        act_type = str(row.get("Activity Type", "")).lower()
        if act_type and "run" not in act_type:
            continue
        title = str(row.get("Title") or row.get("Activity Name") or "Garmin Run").strip()
        raw_dist = str(row.get("Distance", "0")).replace(",", "").strip()
        try:
            dist_mi = float(re.sub(r"[^0-9.]", "", raw_dist) or 0)
        except Exception:
            dist_mi = 0.0
        if dist_mi <= 0:
            continue
        raw_time = str(row.get("Time", "30:00")).strip()
        dur_min = 30.0
        if ":" in raw_time:
            parts = [float(p) for p in raw_time.split(":") if p.replace(".", "", 1).isdigit()]
            if len(parts) == 3:
                dur_min = parts[0] * 60 + parts[1] + parts[2] / 60.0
            elif len(parts) == 2:
                dur_min = parts[0] + parts[1] / 60.0
        try:
            r_date = pd.to_datetime(row.get("Date")).date().isoformat()
        except Exception:
            r_date = datetime.utcnow().date().isoformat()
        runs.append({
            "title": title,
            "distance_mi": round(dist_mi, 2),
            "duration_min": round(max(1.0, dur_min), 1),
            "run_date": r_date,
            "run_type": "Easy",
        })
    return runs
