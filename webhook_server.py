import hashlib
import os
from datetime import datetime
from typing import Any, Dict, List
from zoneinfo import ZoneInfo

import libsql_experimental as libsql
from fastapi import FastAPI, HTTPException, Query, Request

app = FastAPI(title="Running Rivals Apple Watch Webhook")


def get_local_today_str() -> str:
    tz_name = os.environ.get("APP_TIMEZONE", "America/Los_Angeles").strip() or "America/Los_Angeles"
    try:
        return datetime.now(ZoneInfo(tz_name)).strftime("%Y-%m-%d")
    except Exception:
        return datetime.now().strftime("%Y-%m-%d")


def make_watch_token(username: str) -> str:
    secret = os.environ.get("TURSO_AUTH_TOKEN", "runningrivels-secret-salt")
    raw = f"{username.strip().lower()}:{secret}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


def get_db():
    url = os.environ.get("TURSO_DATABASE_URL", "").strip()
    token = os.environ.get("TURSO_AUTH_TOKEN", "").strip()
    if url and token:
        conn = libsql.connect("runningrivels.db", sync_url=url, auth_token=token)
        try:
            conn.sync()
        except ValueError:
            pass
        return conn
    return libsql.connect("runningrivels.db")


def parse_workouts_payload(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Supports both:
    1. Health Auto Export JSON v2: {"data": {"workouts": [...]}}
    2. Free iOS Apple Shortcut JSON: {"miles": 4.2, "minutes": 31.5, "date": "2026-12-07"}
    """
    parsed_runs = []

    # Format 1: Health Auto Export (v2)
    workouts = payload.get("data", {}).get("workouts", [])
    if isinstance(workouts, list) and workouts:
        for w in workouts:
            name = str(w.get("name", "")).lower()
            if name and "run" not in name and "walk" not in name and "jog" not in name:
                continue

            # Distance conversion (supports miles, km, or meters)
            dist_obj = w.get("distance", {})
            if isinstance(dist_obj, dict):
                qty = float(dist_obj.get("qty", 0) or 0)
                units = str(dist_obj.get("units", "mi")).lower()
            else:
                qty = float(dist_obj or 0)
                units = "mi"

            if units in ("km", "kilometers"):
                miles = round(qty * 0.621371, 2)
            elif units in ("m", "meters"):
                miles = round(qty / 1609.344, 2)
            else:
                miles = round(qty, 2)

            # Duration conversion (Health Auto Export sends seconds)
            dur_sec = float(w.get("duration", 0) or 0)
            minutes = round(dur_sec / 60.0, 1) if dur_sec > 300 else round(dur_sec, 1)

            start_raw = str(w.get("start", get_local_today_str()))[:10]
            elev_obj = w.get("elevationUp", {})
            elev_ft = 0.0
            if isinstance(elev_obj, dict):
                e_qty = float(elev_obj.get("qty", 0) or 0)
                e_unit = str(elev_obj.get("units", "ft")).lower()
                elev_ft = round(e_qty * 3.28084, 0) if e_unit == "m" else round(e_qty, 0)

            if miles > 0.05 and minutes > 0.5:
                parsed_runs.append({
                    "run_date": start_raw,
                    "miles": miles,
                    "minutes": minutes,
                    "notes": f"Apple Watch Auto-Sync ({w.get('name', 'Outdoor Run')})",
                    "elev_gain_ft": elev_ft,
                })
        return parsed_runs

    # Format 2: Direct iOS Apple Shortcut JSON
    if "miles" in payload and "minutes" in payload:
        miles = round(float(payload.get("miles", 0) or 0), 2)
        minutes = round(float(payload.get("minutes", 0) or 0), 1)
        run_date = str(payload.get("date", get_local_today_str()))[:10]
        if miles > 0.05 and minutes > 0.5:
            parsed_runs.append({
                "run_date": run_date,
                "miles": miles,
                "minutes": minutes,
                "notes": str(payload.get("notes", "Apple Shortcut Auto-Sync")),
                "elev_gain_ft": float(payload.get("elev_gain_ft", 0) or 0),
            })

    return parsed_runs


@app.get("/health")
def health_check():
    return {"status": "ok", "service": "running-rivals-webhook"}


@app.post("/webhook/watch")
async def receive_watch_workout(
    request: Request,
    user: str = Query(..., min_length=1),
    token: str = Query(..., min_length=10),
):
    clean_user = user.strip()
    expected_token = make_watch_token(clean_user)
    if token.strip() != expected_token:
        raise HTTPException(status_code=401, detail="Invalid watch sync token")

    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    runs_to_save = parse_workouts_payload(payload)
    if not runs_to_save:
        return {"status": "ignored", "reason": "No running workouts found in payload"}

    conn = get_db()
    cur = conn.cursor()

    cur.execute("SELECT username FROM users WHERE username = ?", (clean_user,))
    if not cur.fetchone():
        raise HTTPException(status_code=404, detail="Runner username not found")

    inserted = 0
    for r in runs_to_save:
        # Prevent duplicate syncs for the exact same date, distance, and duration
        cur.execute(
            "SELECT id FROM runs WHERE username = ? AND run_date = ? AND ABS(miles - ?) < 0.02 AND ABS(minutes - ?) < 0.3",
            (clean_user, r["run_date"], r["miles"], r["minutes"]),
        )
        if cur.fetchone():
            continue

        cur.execute(
            """
            INSERT INTO runs (username, run_date, miles, minutes, notes, rpe, soreness, elev_gain_ft, surface)
            VALUES (?, ?, ?, ?, ?, 5, 'Fresh', ?, 'Road')
            """,
            (clean_user, r["run_date"], r["miles"], r["minutes"], r["notes"], r["elev_gain_ft"]),
        )
        inserted += 1

    conn.commit()
    try:
        conn.sync()
    except ValueError:
        pass

    return {"status": "success", "user": clean_user, "runs_imported": inserted}
