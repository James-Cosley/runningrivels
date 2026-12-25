import os
from datetime import datetime
import requests
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

import db

app = FastAPI(title="Running Rivals Auto-Log API")

STRAVA_CLIENT_ID = os.environ.get("STRAVA_CLIENT_ID", "").strip()
STRAVA_CLIENT_SECRET = os.environ.get("STRAVA_CLIENT_SECRET", "").strip()
STRAVA_VERIFY_TOKEN = os.environ.get("STRAVA_VERIFY_TOKEN", "rr_strava_2027").strip()
APP_URL = os.environ.get("APP_URL", "https://www.runningrivels.com").rstrip("/")


def _ensure_strava_cols(conn, is_turso, cur):
    for col in [
        "ALTER TABLE users ADD COLUMN strava_athlete_id TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN strava_access_token TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN strava_refresh_token TEXT DEFAULT ''",
    ]:
        try:
            cur.execute(col)
            db.safe_sync(conn, is_turso)
        except Exception:
            pass


def _refresh_strava_token(conn, is_turso, cur, username: str, refresh_token: str) -> str:
    r = requests.post(
        "https://www.strava.com/oauth/token",
        data={
            "client_id": STRAVA_CLIENT_ID,
            "client_secret": STRAVA_CLIENT_SECRET,
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        },
        timeout=15,
    )
    if not r.ok:
        return ""
    data = r.json()
    new_access = data.get("access_token", "")
    new_refresh = data.get("refresh_token", refresh_token)
    if new_access:
        cur.execute(
            "UPDATE users SET strava_access_token=?, strava_refresh_token=? WHERE username=?",
            (new_access, new_refresh, username),
        )
        db.safe_sync(conn, is_turso)
    return new_access


class AutoRunPayload(BaseModel):
    sync_token: str
    title: str = "Watch Run"
    distance_mi: float
    duration_min: float = 30.0
    run_type: str = "Easy"
    run_date: str | None = None
    source: str = "Apple Watch / Garmin"


def _log_run_for_token(tok: str, title: str, dist: float, mins: float, rtype: str, rdate: str | None, source: str):
    tok = (tok or "").strip()
    if not tok:
        raise HTTPException(status_code=400, detail="Missing sync_token")
    dist = round(float(dist or 0), 2)
    mins = round(max(1.0, float(mins or 30.0)), 1)
    if dist <= 0:
        raise HTTPException(status_code=400, detail="distance_mi must be > 0")
    rdate = (rdate or datetime.utcnow().date().isoformat())[:10]

    conn, is_turso = db.init_db()
    cur = conn.cursor()
    cur.execute("SELECT username FROM users WHERE sync_token = ? LIMIT 1", (tok,))
    row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=401, detail="Invalid sync_token")
    username = row[0]

    cur.execute(
        "SELECT 1 FROM runs WHERE username=? AND run_date=? AND ABS(distance_mi - ?) < 0.05 LIMIT 1",
        (username, rdate, dist),
    )
    if cur.fetchone():
        return {"status": "duplicate_skipped", "username": username, "distance_mi": dist, "run_date": rdate}

    cur.execute(
        "INSERT INTO runs (username, title, distance_mi, duration_min, run_type, notes, run_date, created_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (username, title, dist, mins, rtype, f"Auto-logged via {source}", rdate, datetime.utcnow().isoformat()),
    )
    db.safe_sync(conn, is_turso)
    return {"status": "logged", "username": username, "title": title, "distance_mi": dist, "duration_min": mins, "run_date": rdate}


@app.get("/health")
def health():
    return {"ok": True}


@app.post("/auto-log")
def auto_log_post(payload: AutoRunPayload):
    return _log_run_for_token(
        payload.sync_token, payload.title, payload.distance_mi,
        payload.duration_min, payload.run_type, payload.run_date, payload.source,
    )


@app.get("/auto-log")
def auto_log_get(
    sync_token: str = Query(...),
    dist: float = Query(...),
    min: float = Query(30.0),
    title: str = Query("Watch Run"),
    run_type: str = Query("Easy"),
    date: str | None = Query(None),
    source: str = Query("Apple Watch / Garmin"),
):
    return _log_run_for_token(sync_token, title, dist, min, run_type, date, source)


# ==================== STRAVA OAUTH CALLBACK ====================
@app.get("/strava/callback")
def strava_callback(code: str = Query(...), state: str = Query("")):
    """state = username so we link the Strava account to the right runner."""
    if not STRAVA_CLIENT_ID or not STRAVA_CLIENT_SECRET:
        raise HTTPException(status_code=500, detail="STRAVA_CLIENT_ID / SECRET not configured on Render.")

    r = requests.post(
        "https://www.strava.com/oauth/token",
        data={
            "client_id": STRAVA_CLIENT_ID,
            "client_secret": STRAVA_CLIENT_SECRET,
            "code": code,
            "grant_type": "authorization_code",
        },
        timeout=15,
    )
    if not r.ok:
        raise HTTPException(status_code=400, detail=f"Strava OAuth failed: {r.text}")

    data = r.json()
    athlete_id = str(data.get("athlete", {}).get("id", ""))
    access_token = data.get("access_token", "")
    refresh_token = data.get("refresh_token", "")

    conn, is_turso = db.init_db()
    cur = conn.cursor()
    _ensure_strava_cols(conn, is_turso, cur)
    if state:
        cur.execute(
            "UPDATE users SET strava_athlete_id=?, strava_access_token=?, strava_refresh_token=? WHERE username=?",
            (athlete_id, access_token, refresh_token, state),
        )
        db.safe_sync(conn, is_turso)

    return RedirectResponse(url=f"{APP_URL}/?strava_connected=1")


# ==================== STRAVA LIVE WEBHOOK ====================
@app.get("/strava/webhook")
def strava_webhook_verify(
    hub_mode: str = Query("", alias="hub.mode"),
    hub_challenge: str = Query("", alias="hub.challenge"),
    hub_verify_token: str = Query("", alias="hub.verify_token"),
):
    if hub_verify_token != STRAVA_VERIFY_TOKEN:
        raise HTTPException(status_code=403, detail="Invalid verify token")
    return {"hub.challenge": hub_challenge}


@app.post("/strava/webhook")
async def strava_webhook_event(request: Request):
    event = await request.json()
    if event.get("object_type") != "activity" or event.get("aspect_type") != "create":
        return {"status": "ignored"}

    athlete_id = str(event.get("owner_id", ""))
    activity_id = event.get("object_id")
    if not athlete_id or not activity_id:
        return {"status": "ignored"}

    conn, is_turso = db.init_db()
    cur = conn.cursor()
    _ensure_strava_cols(conn, is_turso, cur)
    cur.execute(
        "SELECT username, strava_access_token, strava_refresh_token FROM users WHERE strava_athlete_id=? LIMIT 1",
        (athlete_id,),
    )
    row = cur.fetchone()
    if not row:
        return {"status": "unknown_athlete"}
    username, access_tok, refresh_tok = row

    act_resp = requests.get(
        f"https://www.strava.com/api/v3/activities/{activity_id}",
        headers={"Authorization": f"Bearer {access_tok}"},
        timeout=15,
    )
    if act_resp.status_code == 401 and refresh_tok:
        access_tok = _refresh_strava_token(conn, is_turso, cur, username, refresh_tok)
        act_resp = requests.get(
            f"https://www.strava.com/api/v3/activities/{activity_id}",
            headers={"Authorization": f"Bearer {access_tok}"},
            timeout=15,
        )
    if not act_resp.ok:
        return {"status": "fetch_failed", "code": act_resp.status_code}

    act = act_resp.json()
    if "run" not in str(act.get("type", "")).lower():
        return {"status": "not_a_run"}

    dist_mi = round(float(act.get("distance", 0)) / 1609.34, 2)
    dur_min = round(max(1.0, float(act.get("moving_time", 0)) / 60.0), 1)
    title = str(act.get("name", "Strava Run")).strip()
    rdate = str(act.get("start_date_local", datetime.utcnow().isoformat()))[:10]

    if dist_mi <= 0:
        return {"status": "zero_distance"}

    cur.execute(
        "SELECT 1 FROM runs WHERE username=? AND run_date=? AND ABS(distance_mi - ?) < 0.05 LIMIT 1",
        (username, rdate, dist_mi),
    )
    if cur.fetchone():
        return {"status": "duplicate_skipped"}

    cur.execute(
        "INSERT INTO runs (username, title, distance_mi, duration_min, run_type, notes, run_date, created_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (username, title, dist_mi, dur_min, "Easy", "Auto-synced via Strava (Garmin / Apple Watch)", rdate, datetime.utcnow().isoformat()),
    )
    db.safe_sync(conn, is_turso)
    return {"status": "logged", "username": username, "distance_mi": dist_mi}
