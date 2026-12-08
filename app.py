import base64
import csv
import hashlib
import hmac
import io
import json
import math
import os
import pathlib
import re
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import libsql_experimental as libsql
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

SITE_URL = os.environ.get("CANONICAL_URL", "https://www.runningrivels.com").strip().rstrip("/")
SITE_DISPLAY = SITE_URL.replace("https://", "").replace("http://", "")

try:
    from rival_matcher import (
        EVENT_TO_DB_COL,
        auto_sync_athlete_prs,
        fetch_full_athlete_prs,
        persist_real_athletic_net_rival,
        resolve_section_from_city,
        search_athletic_net_by_name_or_school,
        search_athletic_net_section_rivals,
    )
except ImportError:
    import rival_matcher as _rm

    EVENT_TO_DB_COL = getattr(
        _rm,
        "EVENT_TO_DB_COL",
        {
            "100m": "pr_100",
            "200m": "pr_200",
            "400m": "pr_400",
            "800m": "pr_800",
            "1200m": "pr_1200",
            "1600m": "pr_1600",
            "3 Mile": "pr_3mi",
            "5K": "pr_5k",
            "Half Marathon": "pr_half",
            "Marathon": "pr_marathon",
        },
    )
    auto_sync_athlete_prs = getattr(
        _rm,
        "auto_sync_athlete_prs",
        lambda conn, cur, target_username, school_hint="", force=False, respect_manual_lock=True: {},
    )
    fetch_full_athlete_prs = getattr(
        _rm,
        "fetch_full_athlete_prs",
        lambda athlete_name, school_or_team="": {},
    )
    persist_real_athletic_net_rival = _rm.persist_real_athletic_net_rival
    resolve_section_from_city = _rm.resolve_section_from_city
    search_athletic_net_section_rivals = _rm.search_athletic_net_section_rivals
    search_athletic_net_by_name_or_school = getattr(
        _rm,
        "search_athletic_net_by_name_or_school",
        lambda q, gender="M", season_year=2026, limit=8: [],
    )

try:
    from PIL import Image, ImageDraw, ImageFont
    HAS_PIL = True
except ImportError:
    HAS_PIL = False


def _patch_streamlit_index_html():
    try:
        idx = pathlib.Path(st.__file__).parent / "static" / "index.html"
        html = idx.read_text(encoding="utf-8")
        if "<title>Streamlit</title>" in html:
            html = html.replace(
                "<title>Streamlit</title>",
                "<title>Running Rivals | Match Your PR &amp; Race Weekly Mileage</title>",
            )
            seo_head = (
                '<meta name="description" content="Running Rivals: Match with runners near your PR, log workouts, map routes, import Strava data, and race weekly mileage." />\n'
                f'<link rel="canonical" href="{SITE_URL}/" />\n'
                "</head>"
            )
            html = html.replace("</head>", seo_head)
            idx.write_text(html, encoding="utf-8")
    except Exception:
        pass


_patch_streamlit_index_html()

st.set_page_config(
    page_title="Running Rivals",
    page_icon="🏃",
    layout="wide",
    initial_sidebar_state="collapsed",
    menu_items={
        "About": "Running Rivals — Match your PR, map runs, import Strava data, and race weekly mileage."
    },
)

# ---------------------------------------------------------
# Standardized 11-Event Catalog, Presets & Contest Modes
# ---------------------------------------------------------
STANDARD_EVENTS = [
    "100m",
    "200m",
    "400m",
    "800m",
    "1200m",
    "1600m",
    "3 Mile",
    "5K",
    "Half Marathon",
    "Marathon",
    "Custom",
]

DEFAULT_EVENT_MARKS = {
    "100m": "11.80",
    "200m": "24.10",
    "400m": "54.00",
    "800m": "2:06.0",
    "1200m": "3:22.0",
    "1600m": "4:55",
    "3 Mile": "17:10",
    "5K": "17:45",
    "Half Marathon": "1:24:30",
    "Marathon": "2:58:00",
    "Custom": "9:45",
}

CONTEST_MODES = ["Weekly Mileage", "Active Days", "Best Effort Points"]

WORKOUT_PRESETS = {
    "Easy": {
        "miles": 4.0,
        "minutes": 32.0,
        "surface": "Road",
        "rpe": 4,
        "notes": "Easy conversational miles + 4×100m strides",
    },
    "Long Run": {
        "miles": 9.0,
        "minutes": 70.0,
        "surface": "Dirt / Trail",
        "rpe": 6,
        "notes": "Steady aerobic long run",
    },
    "Tempo": {
        "miles": 6.0,
        "minutes": 42.0,
        "surface": "Road",
        "rpe": 7,
        "notes": "2 mi warm-up + 20 min threshold tempo + 1 mi cool-down",
    },
    "Intervals": {
        "miles": 5.5,
        "minutes": 40.0,
        "surface": "Track",
        "rpe": 8,
        "notes": "Track workout: 5×1000m @ 5K pace (2:00 rest)",
    },
    "Race": {
        "miles": 3.1,
        "minutes": 18.5,
        "surface": "Grass / XC",
        "rpe": 10,
        "notes": "Race effort — official finish time:",
    },
}


# ---------------------------------------------------------
# SEO Metadata & Schema.org JSON-LD Injector
# ---------------------------------------------------------
def inject_seo_metadata():
    schema_json = {
        "@context": "https://schema.org",
        "@type": "WebApplication",
        "name": "Running Rivals",
        "alternateName": ["RunningRivels", "Running Rivals Analytics"],
        "url": SITE_URL,
        "applicationCategory": "SportsApplication",
        "operatingSystem": "Web, iOS, Android",
        "offers": {"@type": "Offer", "price": "0", "priceCurrency": "USD"},
        "description": (
            "Running Rivals is a competitive running log and team analytics platform featuring "
            "Athletic.net rival matchmaking across 100m to Marathon, automatic PR syncing, Strava archive imports, "
            "interactive route mapping, team chat, course conversion, and NCAA recruiting standards."
        ),
    }
    seo_html = f"""
    <script>
      (function() {{
        try {{
          const doc = window.parent.document;
          const head = doc.head;
          const setMeta = (attrName, attrVal, content) => {{
            let tag = head.querySelector(`meta[${{attrName}}="${{attrVal}}"]`);
            if (!tag) {{
              tag = doc.createElement('meta');
              tag.setAttribute(attrName, attrVal);
              head.appendChild(tag);
            }}
            tag.setAttribute('content', content);
          }};
          setMeta('name', 'description', 'Running Rivals: Match with runners near your PR, map routes, import Strava data, and race weekly mileage.');
          setMeta('name', 'robots', 'index, follow');
          setMeta('property', 'og:title', 'Running Rivals | Match Your PR & Race Weekly Mileage');
          setMeta('property', 'og:description', 'Match with runners near your PR, map runs, import Strava exports, and track team mileage.');
          setMeta('property', 'og:type', 'website');
          setMeta('property', 'og:url', '{SITE_URL}');
          let canon = head.querySelector('link[rel="canonical"]');
          if (!canon) {{
            canon = doc.createElement('link');
            canon.setAttribute('rel', 'canonical');
            head.appendChild(canon);
          }}
          canon.setAttribute('href', '{SITE_URL}');

          let ld = head.querySelector('script[type="application/ld+json"]');
          if (!ld) {{
            ld = doc.createElement('script');
            ld.setAttribute('type', 'application/ld+json');
            head.appendChild(ld);
          }}
          ld.textContent = {json.dumps(json.dumps(schema_json))};
        }} catch(e) {{}}
      }})();
    </script>
    """
    components.html(seo_html, height=0)


# ---------------------------------------------------------
# Timezone & Date Utilities
# ---------------------------------------------------------
def get_local_now() -> datetime:
    tz_name = os.environ.get("APP_TIMEZONE", "America/Los_Angeles").strip() or "America/Los_Angeles"
    try:
        return datetime.now(ZoneInfo(tz_name))
    except Exception:
        return datetime.now()


def get_local_today():
    return get_local_now().date()


def get_week_start(ref_date=None):
    d = ref_date or get_local_today()
    return d - timedelta(days=d.weekday())


def parse_run_date_safe(date_val):
    try:
        return datetime.strptime(str(date_val)[:10], "%Y-%m-%d").date()
    except Exception:
        return get_local_today()


# ---------------------------------------------------------
# Database Connection & Schema Migrations
# ---------------------------------------------------------
def safe_sync(conn):
    if hasattr(conn, "sync"):
        try:
            conn.sync()
        except ValueError:
            pass


def get_db(sync_first: bool = False):
    url = os.environ.get("TURSO_DATABASE_URL", "").strip()
    token = os.environ.get("TURSO_AUTH_TOKEN", "").strip()
    if url and token:
        conn = libsql.connect("runningrivels.db", sync_url=url, auth_token=token)
        if sync_first:
            safe_sync(conn)
        return conn
    return libsql.connect("runningrivels.db")


@st.cache_resource
def init_db():
    conn = get_db(sync_first=True)
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            username TEXT PRIMARY KEY,
            password_hash TEXT NOT NULL,
            recovery_pin_hash TEXT DEFAULT '',
            team TEXT DEFAULT '',
            pr_1600 TEXT DEFAULT '',
            pr_3200 TEXT DEFAULT '',
            pr_5k TEXT DEFAULT '',
            rival TEXT DEFAULT '',
            rivals_list TEXT DEFAULT '[]',
            contest_mode TEXT DEFAULT 'Weekly Mileage',
            weekly_goal REAL DEFAULT 25.0,
            goal_race_name TEXT DEFAULT '',
            goal_race_date TEXT DEFAULT '',
            pr_100 TEXT DEFAULT '',
            pr_400 TEXT DEFAULT '',
            is_ai_rival INTEGER DEFAULT 0,
            last_pr_sync TEXT DEFAULT '',
            pr_locked INTEGER DEFAULT 0
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            run_date TEXT NOT NULL,
            miles REAL NOT NULL,
            minutes REAL NOT NULL,
            notes TEXT DEFAULT '',
            shoe TEXT DEFAULT '',
            start_lat REAL DEFAULT NULL,
            start_lon REAL DEFAULT NULL,
            end_lat REAL DEFAULT NULL,
            end_lon REAL DEFAULT NULL,
            route_coords TEXT DEFAULT '',
            rpe INTEGER DEFAULT 5,
            soreness TEXT DEFAULT 'Fresh',
            elev_gain_ft REAL DEFAULT 0.0,
            surface TEXT DEFAULT 'Road',
            photo_b64 TEXT DEFAULT '',
            is_public INTEGER DEFAULT 1
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS follows (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            follower TEXT NOT NULL,
            following TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE(follower, following)
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS pr_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            event_name TEXT NOT NULL,
            mark_str TEXT NOT NULL,
            seconds REAL NOT NULL,
            recorded_date TEXT NOT NULL
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS nudges (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sender TEXT NOT NULL,
            receiver TEXT NOT NULL,
            message TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS shoes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL,
            shoe_name TEXT NOT NULL,
            initial_miles REAL DEFAULT 0.0
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS kudos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id INTEGER NOT NULL,
            giver TEXT NOT NULL,
            UNIQUE(run_id, giver)
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS comments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id INTEGER NOT NULL,
            author TEXT NOT NULL,
            body TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS team_chat (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            team TEXT NOT NULL,
            author TEXT NOT NULL,
            body TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS team_wod (
            team TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            miles REAL NOT NULL,
            minutes REAL NOT NULL,
            surface TEXT NOT NULL,
            rpe INTEGER NOT NULL,
            notes TEXT NOT NULL,
            posted_by TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS crew_goals (
            team TEXT PRIMARY KEY,
            goal_title TEXT NOT NULL,
            target_miles REAL NOT NULL
        )
    """)

    for alter_sql in [
        "ALTER TABLE users ADD COLUMN recovery_pin_hash TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN rivals_list TEXT DEFAULT '[]'",
        "ALTER TABLE users ADD COLUMN contest_mode TEXT DEFAULT 'Weekly Mileage'",
        "ALTER TABLE users ADD COLUMN weekly_goal REAL DEFAULT 25.0",
        "ALTER TABLE users ADD COLUMN goal_race_name TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN goal_race_date TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN pr_100 TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN pr_200 TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN pr_400 TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN pr_800 TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN pr_1200 TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN pr_3mi TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN pr_half TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN pr_marathon TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN pr_custom_event TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN pr_custom_time TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN is_ai_rival INTEGER DEFAULT 0",
        "ALTER TABLE users ADD COLUMN last_pr_sync TEXT DEFAULT ''",
        "ALTER TABLE users ADD COLUMN pr_locked INTEGER DEFAULT 0",
        "ALTER TABLE runs ADD COLUMN shoe TEXT DEFAULT ''",
        "ALTER TABLE runs ADD COLUMN start_lat REAL DEFAULT NULL",
        "ALTER TABLE runs ADD COLUMN start_lon REAL DEFAULT NULL",
        "ALTER TABLE runs ADD COLUMN end_lat REAL DEFAULT NULL",
        "ALTER TABLE runs ADD COLUMN end_lon REAL DEFAULT NULL",
        "ALTER TABLE runs ADD COLUMN route_coords TEXT DEFAULT ''",
        "ALTER TABLE runs ADD COLUMN rpe INTEGER DEFAULT 5",
        "ALTER TABLE runs ADD COLUMN soreness TEXT DEFAULT 'Fresh'",
        "ALTER TABLE runs ADD COLUMN elev_gain_ft REAL DEFAULT 0.0",
        "ALTER TABLE runs ADD COLUMN surface TEXT DEFAULT 'Road'",
        "ALTER TABLE runs ADD COLUMN photo_b64 TEXT DEFAULT ''",
        "ALTER TABLE runs ADD COLUMN is_public INTEGER DEFAULT 1",
    ]:
        try:
            cur.execute(alter_sql)
        except Exception:
            pass

    conn.commit()
    safe_sync(conn)
    return True


def hash_password(pw: str) -> str:
    salt = os.urandom(16).hex()
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt.encode("utf-8"), 120_000).hex()
    return f"pbkdf2${salt}${dk}"


def verify_password(pw: str, stored_hash: str) -> bool:
    if not stored_hash:
        return False
    if stored_hash.startswith("pbkdf2$"):
        parts = stored_hash.split("$", 2)
        if len(parts) != 3:
            return False
        _, salt, expected_dk = parts
        actual_dk = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt.encode("utf-8"), 120_000).hex()
        return hmac.compare_digest(actual_dk, expected_dk)
    legacy = hashlib.sha256(pw.encode("utf-8")).hexdigest()
    return hmac.compare_digest(legacy, stored_hash)


def make_watch_token(username: str) -> str:
    secret = os.environ.get("TURSO_AUTH_TOKEN", "runningrivels-secret-salt")
    raw = f"{username.strip().lower()}:{secret}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


def make_remember_token(username: str, days: int = 30) -> str:
    secret = os.environ.get("TURSO_AUTH_TOKEN", "runningrivels-secret-salt").encode("utf-8")
    exp = int((datetime.utcnow() + timedelta(days=days)).timestamp())
    payload = f"{username.strip()}:{exp}"
    sig = hmac.new(secret, payload.encode("utf-8"), hashlib.sha256).hexdigest()[:24]
    raw = f"{payload}:{sig}".encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("utf-8")


def verify_remember_token(token: str) -> str | None:
    if not token:
        return None
    try:
        decoded = base64.urlsafe_b64decode(token.encode("utf-8")).decode("utf-8")
        username, exp_str, sig = decoded.rsplit(":", 2)
        if int(exp_str) < int(datetime.utcnow().timestamp()):
            return None
        secret = os.environ.get("TURSO_AUTH_TOKEN", "runningrivels-secret-salt").encode("utf-8")
        expected_sig = hmac.new(secret, f"{username}:{exp_str}".encode("utf-8"), hashlib.sha256).hexdigest()[:24]
        if hmac.compare_digest(sig, expected_sig):
            return username
    except Exception:
        return None
    return None


def calculate_streak(dates_list) -> int:
    if not dates_list:
        return 0
    unique_days = sorted({parse_run_date_safe(d) for d in dates_list}, reverse=True)
    today = get_local_today()
    if unique_days[0] < today - timedelta(days=1):
        return 0
    streak = 1
    for i in range(1, len(unique_days)):
        if unique_days[i - 1] - unique_days[i] == timedelta(days=1):
            streak += 1
        else:
            break
    return streak


def compute_earned_badges(total_miles: float, streak_days: int, run_count: int) -> list[str]:
    badges = []
    if run_count >= 1:
        badges.append("First Run")
    if streak_days >= 7:
        badges.append("7-Day Streak")
    if streak_days >= 30:
        badges.append("30-Day Streak")
    if total_miles >= 50:
        badges.append("50 Mi Club")
    if total_miles >= 100:
        badges.append("100 Mi Club")
    if total_miles >= 250:
        badges.append("250 Mi Season")
    if total_miles >= 500:
        badges.append("500 Mi Club")
    return badges


def compute_acwr(runs_rows, today_dt) -> tuple[float, float, float]:
    last_7_mi = sum(
        float(r[2]) for r in runs_rows
        if 0 <= (today_dt - parse_run_date_safe(r[1])).days <= 6
    )
    last_28_mi = sum(
        float(r[2]) for r in runs_rows
        if 0 <= (today_dt - parse_run_date_safe(r[1])).days <= 27
    )
    chronic_weekly_avg = last_28_mi / 4.0
    ratio = round(last_7_mi / max(chronic_weekly_avg, 1.0), 2) if chronic_weekly_avg > 0 else 1.0
    return round(last_7_mi, 1), round(chronic_weekly_avg, 1), ratio


def compute_rivalry_series_record(my_runs, rival_runs, today_dt, weeks_back: int = 8) -> tuple[int, int, int]:
    wins, losses, ties = 0, 0, 0
    curr_wk_start = get_week_start(today_dt)
    for w in range(weeks_back):
        w_start = curr_wk_start - timedelta(days=7 * w)
        w_end = w_start + timedelta(days=6)
        m_sum = sum(float(r[2]) for r in my_runs if w_start <= parse_run_date_safe(r[1]) <= w_end)
        r_sum = sum(float(x[1]) for x in rival_runs if w_start <= parse_run_date_safe(x[0]) <= w_end)
        if m_sum == 0 and r_sum == 0:
            continue
        if m_sum > r_sum:
            wins += 1
        elif r_sum > m_sum:
            losses += 1
        else:
            ties += 1
    return wins, losses, ties


def compute_last_week_recap(my_runs, rival_runs, today_dt) -> tuple[float, float]:
    curr_wk_start = get_week_start(today_dt)
    last_wk_start = curr_wk_start - timedelta(days=7)
    last_wk_end = curr_wk_start - timedelta(days=1)
    my_last = round(
        sum(float(r[2]) for r in my_runs if last_wk_start <= parse_run_date_safe(r[1]) <= last_wk_end),
        1,
    )
    riv_last = round(
        sum(float(x[1]) for x in rival_runs if last_wk_start <= parse_run_date_safe(x[0]) <= last_wk_end),
        1,
    )
    return my_last, riv_last


def compute_best_weekly_effort_points(run_tuples, week_start_dt) -> float:
    best_pts = 0.0
    for r_dt, r_mi, r_min in run_tuples:
        if parse_run_date_safe(r_dt) >= week_start_dt and float(r_mi) > 0 and float(r_min) > 0:
            meters = float(r_mi) * 1609.344
            sec = float(r_min) * 60.0
            pts = compute_cross_event_points("Custom", sec, custom_meters=meters)
            if pts > best_pts:
                best_pts = pts
    return round(best_pts, 1)


def parse_time_to_seconds(time_str: str):
    if not time_str:
        return None
    s = str(time_str).strip().lower().rstrip("s")
    try:
        if ":" not in s:
            val = float(s)
            return val if val > 0 else None
        parts = [float(p) for p in s.split(":")]
        if len(parts) == 2:
            return parts[0] * 60.0 + parts[1]
        if len(parts) == 3:
            return parts[0] * 3600.0 + parts[1] * 60.0 + parts[2]
    except ValueError:
        return None
    return None


def format_seconds_to_pace(sec: float, include_hundredths: bool = False) -> str:
    if sec <= 0:
        return "0:00"
    hours = int(sec // 3600)
    rem_after_hr = sec % 3600
    mins = int(rem_after_hr // 60)
    rem = rem_after_hr % 60
    if hours > 0:
        whole_sec = int(round(rem))
        if whole_sec == 60:
            mins += 1
            whole_sec = 0
        if mins == 60:
            hours += 1
            mins = 0
        return f"{hours}:{mins:02d}:{whole_sec:02d}"
    if include_hundredths:
        return f"{mins}:{rem:05.2f}" if mins > 0 else f"{rem:.2f}s"
    whole_sec = int(round(rem))
    if whole_sec == 60:
        mins += 1
        whole_sec = 0
    return f"{mins}:{whole_sec:02d}"


def check_and_record_automatic_pr(conn, cur, username: str, miles: float, minutes: float, run_date_str: str, my_all_prs: dict) -> str | None:
    if miles <= 0 or minutes <= 0:
        return None
    total_sec = minutes * 60.0
    distance_windows = [
        ("1600m", 0.98, 1.02, "pr_1600"),
        ("3 Mile", 2.95, 3.04, "pr_3mi"),
        ("5K", 3.05, 3.16, "pr_5k"),
        ("Half Marathon", 13.0, 13.25, "pr_half"),
        ("Marathon", 26.0, 26.45, "pr_marathon"),
    ]
    for ev_name, min_mi, max_mi, db_col in distance_windows:
        if min_mi <= miles <= max_mi:
            old_mark = my_all_prs.get(ev_name, "")
            old_sec = parse_time_to_seconds(old_mark)
            new_mark = format_seconds_to_pace(total_sec, include_hundredths=(ev_name == "1600m"))
            if old_sec is None or total_sec < (old_sec - 0.5):
                cur.execute(f"UPDATE users SET {db_col} = ? WHERE username = ?", (new_mark, username))
                cur.execute(
                    "INSERT INTO pr_history (username, event_name, mark_str, seconds, recorded_date) VALUES (?, ?, ?, ?, ?)",
                    (username, ev_name, new_mark, float(total_sec), run_date_str),
                )
                conn.commit()
                safe_sync(conn)
                if old_sec:
                    diff_s = round(old_sec - total_sec, 1)
                    return f"NEW {ev_name} PR! {new_mark} (beat previous {old_mark} by {diff_s}s)"
                return f"FIRST {ev_name} PR RECORDED: {new_mark}!"
    return None


# ---------------------------------------------------------
# Athletic.net Course-to-Course Converter
# ---------------------------------------------------------
BUILTIN_COURSES = {
    "Woodbridge Cross Country Classic (SilverLakes 3.0 mi)": {"dist_mi": 3.00, "factor": 0.9220},
    "Mt. SAC Cross Country Course (2.93 / 3.0 mi)": {"dist_mi": 2.93, "factor": 0.9850},
    "Woodward Park State Meet Course (Fresno 5000m)": {"dist_mi": 3.10686, "factor": 1.0120},
    "Crystal Springs Cross Country Course (2.95 mi)": {"dist_mi": 2.95, "factor": 0.9920},
    "Stanford Golf Course Invitational (5000m)": {"dist_mi": 3.10686, "factor": 1.0060},
    "Balboa Park / Foot Locker Nationals (5000m)": {"dist_mi": 3.10686, "factor": 1.0240},
    "Van Cortlandt Park Championship Course (5000m)": {"dist_mi": 3.10686, "factor": 1.0310},
    "Van Cortlandt Park Varsity (2.5 mi)": {"dist_mi": 2.50, "factor": 0.8180},
    "Glendoveer NXR Northwest Course (5000m)": {"dist_mi": 3.10686, "factor": 1.0180},
    "Flat Track 5000m (Benchmark 1.000)": {"dist_mi": 3.10686, "factor": 1.0000},
    "Flat Track 3 Mile (4828m)": {"dist_mi": 3.00, "factor": 0.9620},
    "Flat Track 1600m (1 Mile)": {"dist_mi": 0.99419, "factor": 0.2920},
}


def convert_athletic_net_courses(race_a_query: str, race_b_query: str, time_a_str: str, time_a_sec: float):
    for name_a, info_a in BUILTIN_COURSES.items():
        if race_a_query.strip().lower() == name_a.lower():
            for name_b, info_b in BUILTIN_COURSES.items():
                if race_b_query.strip().lower() == name_b.lower():
                    mult = info_b["factor"] / info_a["factor"]
                    return {
                        "converted_sec": time_a_sec * mult,
                        "multiplier": mult,
                        "race_a_resolved": name_a,
                        "race_b_resolved": name_b,
                        "dist_a": f"{info_a['dist_mi']:.2f} mi",
                        "dist_b": f"{info_b['dist_mi']:.2f} mi",
                        "explanation": "Calibrated using official course distance and terrain factors.",
                        "sample_comparisons": [
                            {"Tier": "Top 10 Varsity Boys", "Course A": format_seconds_to_pace(860 * info_a["factor"]), "Course B": format_seconds_to_pace(860 * info_b["factor"])},
                            {"Tier": "Top 50 Varsity Boys", "Course A": format_seconds_to_pace(920 * info_a["factor"]), "Course B": format_seconds_to_pace(920 * info_b["factor"])},
                            {"Tier": "Top 50 Varsity Girls", "Course A": format_seconds_to_pace(1065 * info_a["factor"]), "Course B": format_seconds_to_pace(1065 * info_b["factor"])},
                        ],
                        "source": "Course Rating Engine",
                    }

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if api_key:
        prompt = f"""You are a cross country and track statistician using Athletic.net data.
A runner ran {time_a_str} ({time_a_sec:.2f} seconds) at "{race_a_query}".
Convert this exact performance to an equivalent finish time at "{race_b_query}".
Respond ONLY with valid JSON (no markdown fences) matching this exact schema:
{{
  "race_a_resolved": "Full official race/course name",
  "race_b_resolved": "Full official race/course name",
  "dist_a": "e.g. 3.00 miles or 5000m",
  "dist_b": "e.g. 2.93 miles or 5000m",
  "multiplier": 1.0683,
  "converted_seconds": 993.5,
  "explanation": "1-sentence explanation referencing course distance and terrain.",
  "sample_comparisons": [
    {{"Tier": "Top 10 Varsity Boys", "Course A": "14:20", "Course B": "15:18"}},
    {{"Tier": "Top 50 Varsity Boys", "Course A": "15:05", "Course B": "16:07"}},
    {{"Tier": "Top 50 Varsity Girls", "Course A": "17:30", "Course B": "18:42"}}
  ]
}}"""
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "tools": [{"google_search": {}}],
            "generationConfig": {"temperature": 0.1},
        }
        try:
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=20) as resp:
                raw_json = json.loads(resp.read().decode("utf-8"))
            text_out = raw_json["candidates"][0]["content"]["parts"][0]["text"].strip()
            text_out = re.sub(r"^```(?:json)?\s*|\s*```$", "", text_out).strip()
            parsed = json.loads(text_out)
            mult = float(parsed.get("multiplier", 1.0))
            conv_s = float(parsed.get("converted_seconds", time_a_sec * mult))
            if 0.3 < mult < 3.5:
                conv_s = time_a_sec * mult
            return {
                "converted_sec": conv_s,
                "multiplier": mult,
                "race_a_resolved": parsed.get("race_a_resolved", race_a_query),
                "race_b_resolved": parsed.get("race_b_resolved", race_b_query),
                "dist_a": parsed.get("dist_a", "3.0 mi / 5K"),
                "dist_b": parsed.get("dist_b", "3.0 mi / 5K"),
                "explanation": parsed.get("explanation", "Calibrated from course records and distance factors."),
                "sample_comparisons": parsed.get("sample_comparisons", []),
                "source": "Athletic.net Course Database",
            }
        except Exception:
            pass

    def match_builtin_fuzzy(q: str):
        ql = q.lower()
        for k, v in BUILTIN_COURSES.items():
            if any(tok in ql for tok in ["woodbridge", "silverlakes"]) and "woodbridge" in k.lower():
                return k, v
            if any(tok in ql for tok in ["mt. sac", "mt sac", "mtsac"]) and "mt. sac" in k.lower():
                return k, v
            if any(tok in ql for tok in ["woodward", "state meet", "fresno"]) and "woodward" in k.lower():
                return k, v
            if "crystal" in ql and "crystal" in k.lower():
                return k, v
            if "stanford" in ql and "stanford" in k.lower():
                return k, v
            if any(tok in ql for tok in ["balboa", "foot locker", "footlocker"]) and "balboa" in k.lower():
                return k, v
            if "cortlandt" in ql and "cortlandt" in k.lower():
                return k, v
            if any(tok in ql for tok in ["glendoveer", "nxr"]) and "glendoveer" in k.lower():
                return k, v
            if "3 mile" in ql and "3 mile" in k.lower():
                return k, v
            if "1600" in ql and "1600" in k.lower():
                return k, v
        return q, {"dist_mi": 3.10686, "factor": 1.0050}

    res_a, info_a = match_builtin_fuzzy(race_a_query)
    res_b, info_b = match_builtin_fuzzy(race_b_query)
    mult = info_b["factor"] / info_a["factor"]
    return {
        "converted_sec": time_a_sec * mult,
        "multiplier": mult,
        "race_a_resolved": res_a,
        "race_b_resolved": res_b,
        "dist_a": f"{info_a['dist_mi']:.2f} mi",
        "dist_b": f"{info_b['dist_mi']:.2f} mi",
        "explanation": "Calibrated using baseline course ratings and distance factors.",
        "sample_comparisons": [],
        "source": "Course Rating Engine",
    }


# ---------------------------------------------------------
# Cross-Event Performance Equalizer (All 11 Events)
# ---------------------------------------------------------
EVENT_BENCHMARKS = {
    "100m": {"meters": 100.0, "elite_sec": 9.80, "dev_sec": 13.80},
    "200m": {"meters": 200.0, "elite_sec": 19.80, "dev_sec": 28.50},
    "400m": {"meters": 400.0, "elite_sec": 44.00, "dev_sec": 65.00},
    "800m": {"meters": 800.0, "elite_sec": 102.00, "dev_sec": 160.00},
    "1200m": {"meters": 1200.0, "elite_sec": 162.00, "dev_sec": 260.00},
    "1600m": {"meters": 1609.34, "elite_sec": 225.00, "dev_sec": 365.00},
    "3 Mile": {"meters": 4828.03, "elite_sec": 745.00, "dev_sec": 1265.00},
    "5K": {"meters": 5000.0, "elite_sec": 775.00, "dev_sec": 1320.00},
    "Half Marathon": {"meters": 21097.5, "elite_sec": 3480.00, "dev_sec": 6300.00},
    "Marathon": {"meters": 42195.0, "elite_sec": 7260.00, "dev_sec": 13800.00},
}


def compute_custom_event_benchmark(custom_meters: float) -> dict:
    m = max(float(custom_meters), 50.0)
    elite_sec = 9.80 * ((m / 100.0) ** 1.075)
    dev_sec = 13.80 * ((m / 100.0) ** 1.125)
    return {"meters": m, "elite_sec": elite_sec, "dev_sec": dev_sec}


def compute_cross_event_points(event_name: str, time_sec: float, custom_meters: float = 3000.0) -> float:
    ref = EVENT_BENCHMARKS.get(event_name) or compute_custom_event_benchmark(custom_meters)
    elite = ref["elite_sec"]
    dev = ref["dev_sec"]
    ratio = math.sqrt(0.5)
    zero_sec = (dev - ratio * elite) / (1.0 - ratio)
    if time_sec >= zero_sec:
        return 0.0
    pts = 1000.0 * (((zero_sec - time_sec) / (zero_sec - elite)) ** 2)
    return round(max(pts, 0.0), 1)


def convert_points_to_event_seconds(points: float, target_event: str, custom_meters: float = 3000.0) -> float:
    ref = EVENT_BENCHMARKS.get(target_event) or compute_custom_event_benchmark(custom_meters)
    elite = ref["elite_sec"]
    dev = ref["dev_sec"]
    ratio = math.sqrt(0.5)
    zero_sec = (dev - ratio * elite) / (1.0 - ratio)
    if points <= 0:
        return zero_sec
    frac = math.sqrt(points / 1000.0)
    return zero_sec - frac * (zero_sec - elite)


# ---------------------------------------------------------
# College Recruiting Standards Checker (NCAA D1 / D2 / D3 / NAIA)
# ---------------------------------------------------------
RECRUITING_STANDARDS = {
    "Boys / Men": {
        "100m": {"NCAA D1 Scholarship": 10.55, "NCAA D1 Walk-On / D2": 10.85, "NCAA D3 / NAIA": 11.25},
        "200m": {"NCAA D1 Scholarship": 21.30, "NCAA D1 Walk-On / D2": 21.95, "NCAA D3 / NAIA": 22.80},
        "400m": {"NCAA D1 Scholarship": 47.50, "NCAA D1 Walk-On / D2": 49.20, "NCAA D3 / NAIA": 51.50},
        "800m": {"NCAA D1 Scholarship": 112.0, "NCAA D1 Walk-On / D2": 116.0, "NCAA D3 / NAIA": 122.0},
        "1600m": {"NCAA D1 Scholarship": 252.0, "NCAA D1 Walk-On / D2": 262.0, "NCAA D3 / NAIA": 276.0},
        "3 Mile": {"NCAA D1 Scholarship": 880.0, "NCAA D1 Walk-On / D2": 920.0, "NCAA D3 / NAIA": 975.0},
        "5K": {"NCAA D1 Scholarship": 915.0, "NCAA D1 Walk-On / D2": 955.0, "NCAA D3 / NAIA": 1015.0},
    },
    "Girls / Women": {
        "100m": {"NCAA D1 Scholarship": 11.75, "NCAA D1 Walk-On / D2": 12.15, "NCAA D3 / NAIA": 12.75},
        "200m": {"NCAA D1 Scholarship": 24.10, "NCAA D1 Walk-On / D2": 24.95, "NCAA D3 / NAIA": 26.20},
        "400m": {"NCAA D1 Scholarship": 55.20, "NCAA D1 Walk-On / D2": 57.80, "NCAA D3 / NAIA": 61.50},
        "800m": {"NCAA D1 Scholarship": 131.0, "NCAA D1 Walk-On / D2": 137.0, "NCAA D3 / NAIA": 146.0},
        "1600m": {"NCAA D1 Scholarship": 295.0, "NCAA D1 Walk-On / D2": 310.0, "NCAA D3 / NAIA": 332.0},
        "3 Mile": {"NCAA D1 Scholarship": 1030.0, "NCAA D1 Walk-On / D2": 1085.0, "NCAA D3 / NAIA": 1170.0},
        "5K": {"NCAA D1 Scholarship": 1070.0, "NCAA D1 Walk-On / D2": 1130.0, "NCAA D3 / NAIA": 1220.0},
    },
}


# ---------------------------------------------------------
# Positive / Even / Negative Split Generator (All 11 Events)
# ---------------------------------------------------------
ALL_RACE_DISTANCES = {
    "100m": 100.0,
    "200m": 200.0,
    "400m": 400.0,
    "800m": 800.0,
    "1200m": 1200.0,
    "1600m": 1600.0,
    "3 Mile": 4828.03,
    "5K": 5000.0,
    "Half Marathon": 21097.5,
    "Marathon": 42195.0,
    "Custom": 3000.0,
}


def build_split_strategy_table(
    total_meters: float,
    total_seconds: float,
    strategy: str,
    shift_pct: float,
):
    if total_meters <= 400.0:
        unit_meters = 100.0
        unit_label = "100m"
    elif total_meters <= 5000.0:
        unit_meters = 400.0
        unit_label = "Lap"
    else:
        unit_meters = 1609.344
        unit_label = "Mile"

    num_full = int(total_meters // unit_meters)
    rem_meters = total_meters - (num_full * unit_meters)

    segments = []
    for i in range(num_full):
        if unit_label == "100m":
            segments.append((f"{(i + 1) * 100}m", unit_meters))
        elif unit_label == "Lap":
            segments.append((f"Lap {i + 1} ({int(round((i + 1) * unit_meters))}m)", unit_meters))
        else:
            segments.append((f"Mile {i + 1}", unit_meters))

    if rem_meters > 10.0:
        if unit_label in ("100m", "Lap"):
            segments.append((f"Final {int(round(rem_meters))}m", rem_meters))
        else:
            segments.append((f"Final {rem_meters / 1609.344:.2f} mi", rem_meters))

    n_seg = len(segments)
    if n_seg == 0:
        return pd.DataFrame(), 0.0

    delta = shift_pct / 100.0
    raw_weights = []
    for i in range(n_seg):
        progress = -1.0 + (2.0 * i / max(n_seg - 1, 1))
        if "Negative" in strategy:
            w = 1.0 - (delta / 2.0) * progress
        elif "Positive" in strategy:
            w = 1.0 + (delta / 2.0) * progress
        else:
            w = 1.0
        raw_weights.append(max(w, 0.5))

    weighted_meters = sum(segments[i][1] * raw_weights[i] for i in range(n_seg))
    base_sec_per_meter = total_seconds / weighted_meters

    rows = []
    cum_sec = 0.0
    first_400_sec = 0.0
    for i, (seg_name, seg_m) in enumerate(segments):
        seg_sec = seg_m * base_sec_per_meter * raw_weights[i]
        cum_sec += seg_sec
        pace_per_mile = (seg_sec / seg_m) * 1609.344
        if i == 0:
            first_400_sec = (seg_sec / seg_m) * 400.0
        rows.append({
            "Segment": seg_name,
            "Split": format_seconds_to_pace(seg_sec, True),
            "Pace": f"{format_seconds_to_pace(pace_per_mile)}/mi",
            "Clock": format_seconds_to_pace(cum_sec, True),
        })

    return pd.DataFrame(rows), first_400_sec


# ---------------------------------------------------------
# Shareable 1080x1920 Story Card PNG Generator
# ---------------------------------------------------------
def generate_story_card_png(title: str, subtitle: str, rows: list[tuple[str, str]]):
    if not HAS_PIL:
        return None
    img = Image.new("RGB", (1080, 1920), color=(15, 23, 42))
    draw = ImageDraw.Draw(img)

    try:
        font_lg = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 60)
        font_md = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 42)
        font_sm = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 32)
    except Exception:
        font_lg = ImageFont.load_default()
        font_md = ImageFont.load_default()
        font_sm = ImageFont.load_default()

    draw.rectangle([60, 120, 1020, 320], fill=(30, 41, 59), outline=(14, 165, 233), width=4)
    draw.text((100, 155), title, fill=(248, 250, 252), font=font_lg)
    draw.text((100, 240), subtitle, fill=(56, 189, 248), font=font_sm)

    y = 400
    for label, val in rows:
        draw.rounded_rectangle([60, y, 1020, y + 185], radius=16, fill=(30, 41, 59))
        draw.text((100, y + 32), label, fill=(148, 163, 184), font=font_sm)
        draw.text((100, y + 92), val, fill=(248, 250, 252), font=font_md)
        y += 225

    draw.text((280, 1780), SITE_DISPLAY, fill=(56, 189, 248), font=font_md)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


# ---------------------------------------------------------
# VDOT & Altitude Oxygen Engine
# ---------------------------------------------------------
def compute_vdot(distance_meters: float, time_seconds: float) -> float:
    t_min = time_seconds / 60.0
    v = distance_meters / t_min
    vo2 = -4.60 + 0.182258 * v + 0.000104 * (v ** 2)
    pct_max = 0.8 + 0.1894393 * math.exp(-0.012778 * t_min) + 0.2989558 * math.exp(-0.1932605 * t_min)
    return vo2 / pct_max


def predict_race_seconds_from_vdot(vdot: float, target_meters: float) -> float:
    low, high = 1.0, 360.0
    for _ in range(45):
        mid = (low + high) / 2.0
        est_vdot = compute_vdot(target_meters, mid * 60.0)
        if est_vdot > vdot:
            low = mid
        else:
            high = mid
    return ((low + high) / 2.0) * 60.0


def pace_per_mile_from_vo2_fraction(vdot: float, fraction: float) -> float:
    target_vo2 = vdot * fraction
    a, b, c = 0.000104, 0.182258, -4.60 - target_vo2
    disc = max(b * b - 4 * a * c, 0.0)
    v_m_per_min = (-b + math.sqrt(disc)) / (2 * a)
    meters_per_sec = v_m_per_min / 60.0
    return 1609.344 / meters_per_sec


def altitude_vo2_retention(elevation_ft: float) -> float:
    km = max(0.0, elevation_ft * 0.0003048)
    return max(0.75, 1.0 - 0.0065 * (km ** 1.35))


# ---------------------------------------------------------
# GPX & Strava Bulk Archive (ZIP / CSV) Parser
# ---------------------------------------------------------
def haversine_meters(lat1, lon1, lat2, lon2) -> float:
    r_lat1, r_lon1 = map(math.radians, (lat1, lon1))
    r_lat2, r_lon2 = map(math.radians, (lat2, lon2))
    dlat = r_lat2 - r_lat1
    dlon = r_lon2 - r_lon1
    a = math.sin(dlat / 2) ** 2 + math.cos(r_lat1) * math.cos(r_lat2) * math.sin(dlon / 2) ** 2
    return 6371000.0 * 2.0 * math.asin(math.sqrt(a))


def parse_gpx_bytes(raw_bytes: bytes):
    tree = ET.parse(io.BytesIO(raw_bytes))
    root = tree.getroot()

    ns = {"gpx": "http://www.topografix.com/GPX/1/1"}
    trkpts = root.findall(".//gpx:trkpt", ns)
    if not trkpts:
        trkpts = root.findall(".//{*}trkpt")

    if len(trkpts) < 2:
        return None

    points = []
    for pt in trkpts:
        lat = float(pt.attrib["lat"])
        lon = float(pt.attrib["lon"])
        ts = None
        ele_m = None

        time_el = pt.find("gpx:time", ns)
        if time_el is None:
            time_el = pt.find("{*}time")
        if time_el is not None and time_el.text:
            clean_ts = time_el.text.replace("Z", "+00:00")
            try:
                ts = datetime.fromisoformat(clean_ts)
            except ValueError:
                pass

        ele_el = pt.find("gpx:ele", ns)
        if ele_el is None:
            ele_el = pt.find("{*}ele")
        if ele_el is not None and ele_el.text:
            try:
                ele_m = float(ele_el.text)
            except ValueError:
                pass

        points.append((lat, lon, ts, ele_m))

    cum_distances = [0.0]
    total_meters = 0.0
    elev_gain_meters = 0.0
    mile_splits = []
    current_mile = 1
    mile_start_time = points[0][2]

    for i in range(1, len(points)):
        seg_m = haversine_meters(points[i - 1][0], points[i - 1][1], points[i][0], points[i][1])
        total_meters += seg_m
        cum_distances.append(total_meters)

        if points[i][3] is not None and points[i - 1][3] is not None:
            d_ele = points[i][3] - points[i - 1][3]
            if d_ele > 1.0:
                elev_gain_meters += d_ele

        if total_meters >= current_mile * 1609.344:
            pt_ts = points[i][2]
            if mile_start_time and pt_ts:
                split_sec = (pt_ts - mile_start_time).total_seconds()
                mile_splits.append({
                    "Mile": f"Mile {current_mile}",
                    "Split": f"{format_seconds_to_pace(split_sec)}/mi",
                    "Clock": format_seconds_to_pace((pt_ts - points[0][2]).total_seconds()),
                })
                mile_start_time = pt_ts
            else:
                mile_splits.append({
                    "Mile": f"Mile {current_mile}",
                    "Split": "—",
                    "Clock": "—",
                })
            current_mile += 1

    rem_meters = total_meters - (current_mile - 1) * 1609.344
    if rem_meters > 240 and points[-1][2] and mile_start_time:
        rem_miles = rem_meters / 1609.344
        rem_sec = (points[-1][2] - mile_start_time).total_seconds()
        pace_sec = rem_sec / rem_miles
        mile_splits.append({
            "Mile": f"Final {rem_miles:.2f} mi",
            "Split": f"{format_seconds_to_pace(pace_sec)}/mi",
            "Clock": format_seconds_to_pace((points[-1][2] - points[0][2]).total_seconds()),
        })

    miles = round(total_meters / 1609.344, 2)
    elev_gain_ft = round(elev_gain_meters * 3.28084, 0)

    valid_ts = [p[2] for p in points if p[2] is not None]
    if len(valid_ts) >= 2:
        elapsed_seconds = (valid_ts[-1] - valid_ts[0]).total_seconds()
        minutes = round(max(elapsed_seconds / 60.0, 0.1), 1)
        run_date = valid_ts[0].date()
    else:
        minutes = 0.0
        run_date = get_local_today()

    gap_pace_str = ""
    if miles > 0 and minutes > 0:
        actual_pace_sec = (minutes * 60.0) / miles
        climb_per_mile = elev_gain_ft / miles
        adjustment_sec = (climb_per_mile / 100.0) * 12.0
        flat_equiv_sec = max(actual_pace_sec - adjustment_sec, 180.0)
        gap_pace_str = format_seconds_to_pace(flat_equiv_sec)

    trimmed_coords = [
        [round(points[i][0], 5), round(points[i][1], 5)]
        for i in range(len(points))
        if 150.0 <= cum_distances[i] <= max(total_meters - 150.0, 150.0)
    ]
    if len(trimmed_coords) < 2:
        trimmed_coords = [[round(p[0], 5), round(p[1], 5)] for p in points]

    if len(trimmed_coords) > 120:
        step = len(trimmed_coords) / 120.0
        trimmed_coords = [trimmed_coords[int(i * step)] for i in range(120)]

    name_el = root.find(".//gpx:trk/gpx:name", ns) or root.find(".//{*}trk/{*}name")
    title = name_el.text.strip() if (name_el is not None and name_el.text) else "Watch Workout"

    return {
        "miles": miles,
        "minutes": minutes,
        "date": run_date,
        "title": title,
        "elev_gain_ft": elev_gain_ft,
        "gap_pace": gap_pace_str,
        "start_lat": points[0][0],
        "start_lon": points[0][1],
        "end_lat": points[-1][0],
        "end_lon": points[-1][1],
        "route_coords": trimmed_coords,
        "map_df": pd.DataFrame(trimmed_coords, columns=["lat", "lon"]),
        "splits_df": pd.DataFrame(mile_splits),
    }


def parse_gpx_file(uploaded_file):
    uploaded_file.seek(0)
    return parse_gpx_bytes(uploaded_file.read())


def _parse_strava_date(raw_date: str) -> str:
    raw_date = str(raw_date or "").strip()
    for fmt in ("%b %d, %Y, %I:%M:%S %p", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%SZ", "%m/%d/%Y %H:%M:%S", "%Y-%m-%d"):
        try:
            return str(datetime.strptime(raw_date, fmt).date())
        except ValueError:
            continue
    return str(get_local_today())


def parse_strava_bulk_export(uploaded_file) -> list[dict]:
    uploaded_file.seek(0)
    raw = uploaded_file.read()
    fname = uploaded_file.name.lower()
    extracted_runs = []

    def parse_activities_csv_text(csv_text: str, gpx_lookup: dict | None = None):
        reader = csv.DictReader(io.StringIO(csv_text))
        for row in reader:
            act_type = (row.get("Activity Type") or row.get("type") or "").strip().lower()
            if act_type and "run" not in act_type:
                continue

            raw_dist = row.get("Distance") or row.get("distance") or "0"
            try:
                dist_val = float(str(raw_dist).replace(",", ""))
            except ValueError:
                dist_val = 0.0

            if dist_val > 500:
                miles = round(dist_val / 1609.344, 2)
            else:
                miles = round(dist_val * 0.621371, 2)

            raw_time = row.get("Moving Time") or row.get("Elapsed Time") or row.get("moving_time") or "0"
            try:
                sec_val = float(str(raw_time).replace(",", ""))
            except ValueError:
                sec_val = 0.0
            minutes = round(max(sec_val / 60.0, 0.1), 1)

            if miles < 0.1 or minutes < 0.5:
                continue

            run_dt = _parse_strava_date(row.get("Activity Date") or row.get("start_date_local") or "")
            act_name = (row.get("Activity Name") or row.get("name") or "Strava Run").strip()
            act_desc = (row.get("Activity Description") or "").strip()
            notes = f"{act_name} — {act_desc}".strip(" —") if act_desc else act_name
            shoe = (row.get("Activity Gear") or "").strip()

            elev_raw = row.get("Elevation Gain") or "0"
            try:
                elev_ft = round(float(str(elev_raw).replace(",", "")) * 3.28084, 0)
            except ValueError:
                elev_ft = 0.0

            s_lat = s_lon = e_lat = e_lon = None
            r_coords_json = ""
            rel_file = (row.get("Filename") or "").strip()
            if gpx_lookup and rel_file:
                base_fn = os.path.basename(rel_file).lower()
                if base_fn in gpx_lookup:
                    gpx_parsed = gpx_lookup[base_fn]
                    s_lat = gpx_parsed["start_lat"]
                    s_lon = gpx_parsed["start_lon"]
                    e_lat = gpx_parsed["end_lat"]
                    e_lon = gpx_parsed["end_lon"]
                    r_coords_json = json.dumps(gpx_parsed["route_coords"])

            extracted_runs.append({
                "run_date": run_dt,
                "miles": miles,
                "minutes": minutes,
                "notes": notes,
                "shoe": shoe,
                "elev_gain_ft": elev_ft,
                "start_lat": s_lat,
                "start_lon": s_lon,
                "end_lat": e_lat,
                "end_lon": e_lon,
                "route_coords": r_coords_json,
            })

    if fname.endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
            gpx_map = {}
            for member in zf.namelist():
                if member.lower().endswith(".gpx"):
                    try:
                        parsed_g = parse_gpx_bytes(zf.read(member))
                        if parsed_g:
                            gpx_map[os.path.basename(member).lower()] = parsed_g
                    except Exception:
                        pass

            csv_members = [m for m in zf.namelist() if m.lower().endswith("activities.csv")]
            if csv_members:
                csv_str = zf.read(csv_members[0]).decode("utf-8", errors="ignore")
                parse_activities_csv_text(csv_str, gpx_lookup=gpx_map)
            else:
                for g_info in gpx_map.values():
                    extracted_runs.append({
                        "run_date": str(g_info["date"]),
                        "miles": g_info["miles"],
                        "minutes": g_info["minutes"] or 25.0,
                        "notes": g_info["title"],
                        "shoe": "",
                        "elev_gain_ft": g_info["elev_gain_ft"],
                        "start_lat": g_info["start_lat"],
                        "start_lon": g_info["start_lon"],
                        "end_lat": g_info["end_lat"],
                        "end_lon": g_info["end_lon"],
                        "route_coords": json.dumps(g_info["route_coords"]),
                    })
    else:
        parse_activities_csv_text(raw.decode("utf-8", errors="ignore"))

    return extracted_runs


def find_matched_course_comparison(my_runs, new_miles, new_minutes, s_lat, s_lon, e_lat, e_lon):
    if s_lat is None or e_lat is None:
        return None
    matches = []
    for r in my_runs:
        if r[6] is not None and r[8] is not None:
            dist_diff = abs(float(r[2]) - new_miles)
            start_gap = haversine_meters(s_lat, s_lon, float(r[6]), float(r[7]))
            end_gap = haversine_meters(e_lat, e_lon, float(r[8]), float(r[9]))
            if dist_diff <= 0.25 and start_gap <= 150.0 and end_gap <= 150.0:
                matches.append(r)

    if not matches:
        return None

    prev = matches[0]
    prev_sec = float(prev[3]) * 60.0
    curr_sec = new_minutes * 60.0
    diff_sec = round(prev_sec - curr_sec)
    if diff_sec > 0:
        return f"Same Route #{len(matches) + 1}: {diff_sec}s faster than {prev[1]}."
    elif diff_sec < 0:
        return f"Same Route #{len(matches) + 1}: {abs(diff_sec)}s slower than {prev[1]}."
    return f"Same Route #{len(matches) + 1}: Exact tie with {prev[1]}."


# ---------------------------------------------------------
# Interactive Click-to-Draw Route Mapper (Leaflet + OSM)
# ---------------------------------------------------------
def render_interactive_route_mapper(center_lat: float = 33.042, center_lon: float = -116.868):
    map_html = f"""
    <!DOCTYPE html>
    <html>
    <head>
      <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css" />
      <script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
      <style>
        body {{ margin: 0; font-family: Inter, sans-serif; background: #0f172a; color: #f8fafc; }}
        #toolbar {{
          display: flex; flex-wrap: wrap; gap: 8px; align-items: center;
          padding: 8px 10px; background: #1e293b; border-bottom: 1px solid #334155;
        }}
        button {{
          background: #0284c7; color: #fff; border: none; padding: 6px 12px;
          border-radius: 6px; font-weight: 600; cursor: pointer; font-size: 13px;
        }}
        button.sec {{ background: #334155; }}
        button.danger {{ background: #dc2626; }}
        #map {{ height: 320px; width: 100%; }}
        #status {{ font-size: 13px; font-weight: 600; color: #38bdf8; margin-left: auto; }}
        #outputBox {{
          padding: 8px 10px; background: #131c31; font-size: 12px;
          display: flex; gap: 8px; align-items: center;
        }}
        input {{
          flex: 1; background: #1e293b; color: #f8fafc; border: 1px solid #334155;
          padding: 6px 8px; border-radius: 6px; font-size: 12px;
        }}
      </style>
    </head>
    <body>
      <div id="toolbar">
        <button type="button" onclick="locateMe()">My Location</button>
        <button type="button" class="sec" onclick="undoPoint()">Undo Point</button>
        <button type="button" class="danger" onclick="clearMap()">Clear</button>
        <span id="status">Tap map to draw route: 0.00 mi</span>
      </div>
      <div id="map"></div>
      <div id="outputBox">
        <input id="routePayload" readonly placeholder="Tap points on the map above, then copy route code..." />
        <button type="button" onclick="copyPayload()">Copy Route</button>
      </div>
      <script>
        const map = L.map('map').setView([{center_lat}, {center_lon}], 13);
        L.tileLayer('https://{{s}}.tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png', {{
          maxZoom: 19,
          attribution: '&copy; OpenStreetMap'
        }}).addTo(map);

        let pts = [];
        let markers = [];
        let poly = L.polyline([], {{ color: '#0284c7', weight: 5 }}).addTo(map);

        function haversineMiles(lat1, lon1, lat2, lon2) {{
          const R = 3958.8;
          const dLat = (lat2 - lat1) * Math.PI / 180;
          const dLon = (lon2 - lon1) * Math.PI / 180;
          const a = Math.sin(dLat/2)**2 + Math.cos(lat1*Math.PI/180)*Math.cos(lat2*Math.PI/180)*Math.sin(dLon/2)**2;
          return R * 2 * Math.asin(Math.sqrt(a));
        }}

        function recalc() {{
          poly.setLatLngs(pts);
          let miles = 0;
          for (let i = 1; i < pts.length; i++) {{
            miles += haversineMiles(pts[i-1][0], pts[i-1][1], pts[i][0], pts[i][1]);
          }}
          const rounded = Math.round(miles * 100) / 100;
          document.getElementById('status').innerText = 'Route Distance: ' + rounded.toFixed(2) + ' mi (' + pts.length + ' pts)';
          if (pts.length >= 2) {{
            document.getElementById('routePayload').value = JSON.stringify({{ miles: rounded, coords: pts }});
          }} else {{
            document.getElementById('routePayload').value = '';
          }}
        }}

        map.on('click', function(e) {{
          const lat = Math.round(e.latlng.lat * 100000) / 100000;
          const lng = Math.round(e.latlng.lng * 100000) / 100000;
          pts.push([lat, lng]);
          const m = L.circleMarker([lat, lng], {{ radius: 5, color: '#38bdf8', fillOpacity: 1 }}).addTo(map);
          markers.push(m);
          recalc();
        }});

        function undoPoint() {{
          if (pts.length > 0) {{
            pts.pop();
            const m = markers.pop();
            if (m) map.removeLayer(m);
            recalc();
          }}
        }}

        function clearMap() {{
          pts = [];
          markers.forEach(m => map.removeLayer(m));
          markers = [];
          recalc();
        }}

        function locateMe() {{
          if (navigator.geolocation) {{
            navigator.geolocation.getCurrentPosition(pos => {{
              map.setView([pos.coords.latitude, pos.coords.longitude], 14);
            }});
          }}
        }}

        function copyPayload() {{
          const box = document.getElementById('routePayload');
          if (!box.value) return;
          box.select();
          navigator.clipboard.writeText(box.value);
          document.getElementById('status').innerText = 'Copied! Paste into Map Route box below.';
        }}
      </script>
    </body>
    </html>
    """
    components.html(map_html, height=415)


# ---------------------------------------------------------
# Help & Device Integration Popover
# ---------------------------------------------------------
def render_help_center(webhook_url: str = ""):
    with st.popover("Help & Sync", use_container_width=False):
        turso_url = os.getenv("TURSO_DATABASE_URL", "").strip()
        turso_token = os.getenv("TURSO_AUTH_TOKEN", "").strip()
        is_cloud_synced = bool(turso_url and turso_token)
        status_label = "Turso Cloud Active" if is_cloud_synced else "Local SQLite Mode"

        st.markdown(
            f"""
            <div class="white-card" style="background-color: #FFFFFF; border: 1px solid #000000; border-radius: 6px; padding: 0.5rem 0.75rem; font-size: 0.85rem; margin-bottom: 0.6rem;">
                <strong>Database:</strong> {status_label}
            </div>
            """,
            unsafe_allow_html=True,
        )

        h_strava, h_watch, h_shortcut = st.tabs(["Strava Import", "Watch Sync", "iOS Shortcut"])
        with h_strava:
            st.markdown(
                "1. On Strava.com go to **Settings → My Account → Download or Delete Your Account → Request Your Archive**.\n"
                "2. Upload the `.ZIP` file (or `activities.csv`) inside **Log Run → Import Strava Data**."
            )
        with h_watch:
            st.markdown(
                "1. Copy your **Webhook URL** in **Log Run**.\n"
                "2. In **Health Auto Export**, add a REST API automation (`POST`, `Workouts`, `JSON v2`)."
            )
            if webhook_url:
                st.code(webhook_url, language="text")

        with h_shortcut:
            st.markdown(
                "1. Open **Apple Shortcuts** → **Find Health Samples** (`Workouts`, Limit `1`).\n"
                "2. Add **Get Contents of URL** (`POST` JSON with `miles`, `minutes`, `date`)."
            )


# ---------------------------------------------------------
# Splits, VDOT, 7-Day Plan, Environmental & Track Tools
# ---------------------------------------------------------
def render_splits_and_vdot_tools(
    default_5k_pr: str = "18:30",
    target_weekly_miles: float = 30.0,
    rival_ghost_options: dict | None = None,
):
    sub_splits, sub_vdot, sub_plan, sub_env, sub_track, sub_timer, sub_warmup = st.tabs([
        "Splits",
        "VDOT",
        "7-Day Plan",
        "Weather & Altitude",
        "Lane Staggers",
        "Lap Timer",
        "Warm-Up",
    ])

    with sub_splits:
        c1, c2 = st.columns(2)
        with c1:
            distance_choice = st.selectbox("Distance", STANDARD_EVENTS, index=5, key="split_dist_sel")
            custom_split_meters = 3000.0
            if distance_choice == "Custom":
                custom_split_meters = st.number_input("Meters", min_value=50.0, max_value=100000.0, value=3000.0, step=100.0, key="split_custom_m")
        with c2:
            goal_time_str = st.text_input("Target Time", value=DEFAULT_EVENT_MARKS.get(distance_choice, "5:00"), key="split_goal_time")

        s1, s2 = st.columns([1.3, 1])
        with s1:
            split_strategy = st.radio("Pacing", ["Even Splits", "Negative Split", "Positive Split"], horizontal=True)
        with s2:
            shift_pct = 0.0 if split_strategy == "Even Splits" else st.slider("Shift (%)", 1.0, 10.0, 3.0, 0.5)

        total_meters = custom_split_meters if distance_choice == "Custom" else ALL_RACE_DISTANCES[distance_choice]
        total_seconds = parse_time_to_seconds(goal_time_str)

        if not total_seconds or total_seconds <= 0:
            st.warning("Enter a valid time (e.g., 4:55 or 17:45).")
            lap_400_sec = 75.0
        else:
            avg_sec_per_meter = total_seconds / total_meters
            splits_df, opening_400 = build_split_strategy_table(total_meters, total_seconds, split_strategy, shift_pct)
            lap_400_sec = opening_400 if opening_400 > 0 else (avg_sec_per_meter * 400.0)

            m1, m2, m3 = st.columns(3)
            m1.metric("200m Pace", format_seconds_to_pace(avg_sec_per_meter * 200.0, True))
            m2.metric("400m Pace", format_seconds_to_pace(avg_sec_per_meter * 400.0, True))
            m3.metric("Mile Pace", format_seconds_to_pace(avg_sec_per_meter * 1609.344, True))

            if not splits_df.empty:
                st.dataframe(splits_df, use_container_width=True, hide_index=True)

    with sub_vdot:
        vc1, vc2 = st.columns(2)
        with vc1:
            ref_dist_label = st.selectbox("Event", ["1600m", "3 Mile", "5K", "Half Marathon", "Marathon"], index=2)
        with vc2:
            ref_time_input = st.text_input("Finish Time", value=default_5k_pr if default_5k_pr else "18:30")

        ref_meters_map = {"1600m": 1600.0, "3 Mile": 4828.03, "5K": 5000.0, "Half Marathon": 21097.5, "Marathon": 42195.0}
        ref_sec = parse_time_to_seconds(ref_time_input)
        if not ref_sec or ref_sec < 180:
            st.warning("Enter a valid race time (e.g., 4:45 or 18:30).")
            vdot_score = 52.0
        else:
            vdot_score = compute_vdot(ref_meters_map[ref_dist_label], ref_sec)
            st.metric("VDOT Score", f"{vdot_score:.1f}")

            easy_slow = pace_per_mile_from_vo2_fraction(vdot_score, 0.62)
            easy_fast = pace_per_mile_from_vo2_fraction(vdot_score, 0.70)
            thresh_pace = pace_per_mile_from_vo2_fraction(vdot_score, 0.88)
            interval_pace = pace_per_mile_from_vo2_fraction(vdot_score, 0.98)
            rep_pace = pace_per_mile_from_vo2_fraction(vdot_score, 1.05)

            p_col, r_col = st.columns(2)
            with p_col:
                st.markdown("**Training Paces**")
                paces_df = pd.DataFrame([
                    {"Zone": "Easy", "Pace": f"{format_seconds_to_pace(easy_fast)}–{format_seconds_to_pace(easy_slow)}/mi"},
                    {"Zone": "Threshold", "Pace": f"{format_seconds_to_pace(thresh_pace)}/mi"},
                    {"Zone": "Interval", "Pace": f"{format_seconds_to_pace(interval_pace)}/mi ({format_seconds_to_pace(interval_pace / 4.023, True)}/400m)"},
                    {"Zone": "Repetition", "Pace": f"{format_seconds_to_pace(rep_pace)}/mi ({format_seconds_to_pace(rep_pace / 8.046, True)}/200m)"},
                ])
                st.dataframe(paces_df, use_container_width=True, hide_index=True)

            with r_col:
                st.markdown("**Race Equivalents**")
                eq_rows = []
                for label, dist_m in [("800m", 800.0), ("1600m", 1600.0), ("3 Mile", 4828.03), ("5K", 5000.0), ("Half Marathon", 21097.5), ("Marathon", 42195.0)]:
                    pred_s = predict_race_seconds_from_vdot(vdot_score, dist_m)
                    eq_rows.append({"Distance": label, "Time": format_seconds_to_pace(pred_s)})
                st.dataframe(pd.DataFrame(eq_rows), use_container_width=True, hide_index=True)

    with sub_plan:
        pc1, pc2 = st.columns(2)
        with pc1:
            plan_miles = st.number_input("Weekly Miles", min_value=10.0, max_value=120.0, value=float(target_weekly_miles), step=2.0)
        with pc2:
            plan_focus = st.selectbox("Phase", ["Base Building", "Mid-Season Speed", "Championship Taper"])

        easy_p = format_seconds_to_pace(pace_per_mile_from_vo2_fraction(vdot_score, 0.66))
        tempo_p = format_seconds_to_pace(pace_per_mile_from_vo2_fraction(vdot_score, 0.88))
        int_400 = format_seconds_to_pace(pace_per_mile_from_vo2_fraction(vdot_score, 0.98) / 4.023, True)

        if "Base" in plan_focus:
            w_schedule = [
                ("Mon", f"{round(plan_miles * 0.16, 1)} mi Easy + 4×100m strides", f"{easy_p}/mi"),
                ("Tue", f"{round(plan_miles * 0.18, 1)} mi Fartlek (6×2 min surge)", f"{tempo_p}/mi"),
                ("Wed", f"{round(plan_miles * 0.14, 1)} mi Recovery", f"{easy_p}/mi"),
                ("Thu", f"{round(plan_miles * 0.18, 1)} mi Hill Repeats", f"{easy_p}/mi"),
                ("Fri", f"{round(plan_miles * 0.10, 1)} mi Shakeout", f"{easy_p}/mi"),
                ("Sat", f"{round(plan_miles * 0.24, 1)} mi Long Run", f"{easy_p}→{tempo_p}"),
                ("Sun", "Rest / Mobility", "Rest"),
            ]
        elif "Mid-Season" in plan_focus:
            w_schedule = [
                ("Mon", f"{round(plan_miles * 0.15, 1)} mi Easy + Strides", f"{easy_p}/mi"),
                ("Tue", f"{round(plan_miles * 0.18, 1)} mi 5×1000m (2:00 rest)", f"{int_400}/400m"),
                ("Wed", f"{round(plan_miles * 0.14, 1)} mi Recovery", f"{easy_p}/mi"),
                ("Thu", f"{round(plan_miles * 0.18, 1)} mi 3×1 Mi Tempo (1:00 rest)", f"{tempo_p}/mi"),
                ("Fri", f"{round(plan_miles * 0.12, 1)} mi Shakeout + Strides", f"{easy_p}/mi"),
                ("Sat", f"{round(plan_miles * 0.23, 1)} mi Race / Long Run", "Race Pace"),
                ("Sun", "Rest / Mobility", "Rest"),
            ]
        else:
            taper_mi = round(plan_miles * 0.65, 1)
            w_schedule = [
                ("Mon", f"{round(taper_mi * 0.20, 1)} mi Easy + Strides", f"{easy_p}/mi"),
                ("Tue", f"{round(taper_mi * 0.24, 1)} mi 4×400m @ Race Pace", f"{int_400}/400m"),
                ("Wed", f"{round(taper_mi * 0.18, 1)} mi Recovery", f"{easy_p}/mi"),
                ("Thu", f"{round(taper_mi * 0.20, 1)} mi Easy + 3×200m", f"{easy_p}/mi"),
                ("Fri", f"{round(taper_mi * 0.18, 1)} mi 15 min Shakeout", f"{easy_p}/mi"),
                ("Sat", "RACE DAY", "Peak"),
                ("Sun", "Rest", "Rest"),
            ]
        st.dataframe(pd.DataFrame(w_schedule, columns=["Day", "Workout", "Pace"]), use_container_width=True, hide_index=True)

    with sub_env:
        e1, e2, e3 = st.columns(3)
        with e1:
            st.markdown("**Altitude**")
            alt_time_str = st.text_input("Sea-Level Time", value="17:30")
            elev_ft = st.number_input("Elevation (ft)", min_value=0, max_value=12000, value=5400, step=200)
            alt_sec = parse_time_to_seconds(alt_time_str)
            if alt_sec:
                ret = altitude_vo2_retention(elev_ft)
                alt_equiv_sec = alt_sec / ret
                st.metric(f"At {elev_ft:,} ft", format_seconds_to_pace(alt_equiv_sec, True), delta=f"+{round(alt_equiv_sec - alt_sec, 1)}s", delta_color="inverse")
        with e2:
            st.markdown("**Heat & Humidity**")
            base_pace_str = st.text_input("Pace (/mi)", value="6:00")
            temp_f = st.slider("Temp (°F)", 50, 105, 82)
            humidity_pct = st.slider("Humidity (%)", 10, 100, 55)
            bp_sec = parse_time_to_seconds(base_pace_str)
            if bp_sec:
                heat_pen = max(0.0, (temp_f - 60) * 0.45) + max(0.0, (humidity_pct - 50) * 0.12)
                st.metric("Adjusted Pace", f"{format_seconds_to_pace(bp_sec + heat_pen)}/mi", delta=f"+{heat_pen:.1f}s/mi", delta_color="inverse")
        with e3:
            st.markdown("**Wind & Fueling**")
            wind_mph = st.slider("Wind (mph)", -20, 25, 12)
            wind_delta_sec = round(wind_mph * 0.85 if wind_mph > 0 else wind_mph * 0.45, 1)
            body_wt = st.number_input("Weight (lbs)", 80, 300, 140, 2)
            st.metric("Wind Impact", f"{wind_delta_sec:+.1f}s/mi", delta="Headwind" if wind_delta_sec > 0 else "Tailwind", delta_color="inverse" if wind_delta_sec > 0 else "normal")
            st.caption(f"Pre-race: `{round(body_wt * 0.8)}g` carbs + `{round(body_wt * 0.12)} oz` water.")

    with sub_track:
        lane_rows = []
        for lane in range(1, 9):
            extra_per_lap = round((lane - 1) * 7.67, 2)
            lane_rows.append({
                "Lane": f"Lane {lane}",
                "200m": f"+{round(extra_per_lap / 2.0, 2)} m",
                "400m": f"+{extra_per_lap} m",
                "1600m": f"+{round(extra_per_lap * 4.0, 1)} m",
            })
        st.dataframe(pd.DataFrame(lane_rows), use_container_width=True, hide_index=True)

    with sub_timer:
        default_beep = round(lap_400_sec, 1)
        if rival_ghost_options:
            ghost_labels = ["Custom / Splits Tab Pace"] + list(rival_ghost_options.keys())
            picked_ghost = st.selectbox("Rival Ghost Pace Beep (400m Lap)", ghost_labels, key="ghost_beep_sel")
            if picked_ghost != "Custom / Splits Tab Pace":
                default_beep = round(rival_ghost_options[picked_ghost], 1)

        target_lap_sec = st.number_input("Lap Beep Interval (sec)", min_value=10.0, max_value=600.0, value=float(default_beep), step=0.1)
        timer_html = f"""
        <div style="background:#1e293b; color:#f8fafc; padding:16px; border-radius:10px; border:1px solid #334155; font-family:Inter, sans-serif;">
          <div style="font-size:38px; font-weight:700; text-align:center; margin-bottom:10px; font-variant-numeric:tabular-nums;" id="clock">00:00.0</div>
          <div style="display:flex; gap:8px; justify-content:center; margin-bottom:12px;">
            <button onclick="startTimer()" style="background:#16a34a; color:#fff; border:none; padding:9px 16px; border-radius:6px; font-weight:600; cursor:pointer;">Start</button>
            <button onclick="recordLap()" style="background:#0284c7; color:#fff; border:none; padding:9px 16px; border-radius:6px; font-weight:600; cursor:pointer;">Split</button>
            <button onclick="resetTimer()" style="background:#dc2626; color:#fff; border:none; padding:9px 16px; border-radius:6px; font-weight:600; cursor:pointer;">Reset</button>
          </div>
          <div id="laps" style="font-size:14px; max-height:150px; overflow-y:auto;"></div>
        </div>
        <script>
          let startTime = 0, elapsed = 0, timerId = null, lastLapTime = 0, lapCount = 0, lastBeepIndex = 0;
          const targetBeepMs = {target_lap_sec} * 1000;
          function playBeep() {{
            try {{
              const ctx = new (window.AudioContext || window.webkitAudioContext)();
              const osc = ctx.createOscillator();
              osc.type = 'sine';
              osc.frequency.setValueAtTime(880, ctx.currentTime);
              osc.connect(ctx.destination);
              osc.start();
              osc.stop(ctx.currentTime + 0.2);
            }} catch(e) {{}}
          }}
          function fmt(ms) {{
            const totalSec = ms / 1000;
            const m = Math.floor(totalSec / 60);
            const s = (totalSec % 60).toFixed(1).padStart(4, '0');
            return String(m).padStart(2, '0') + ':' + s;
          }}
          function update() {{
            const now = Date.now();
            elapsed = now - startTime;
            document.getElementById('clock').innerText = fmt(elapsed);
            const beepIdx = Math.floor(elapsed / targetBeepMs);
            if (beepIdx > lastBeepIndex) {{
              lastBeepIndex = beepIdx;
              playBeep();
            }}
          }}
          function startTimer() {{
            if (timerId) return;
            startTime = Date.now() - elapsed;
            timerId = setInterval(update, 50);
          }}
          function recordLap() {{
            if (!elapsed) return;
            lapCount += 1;
            const split = elapsed - lastLapTime;
            lastLapTime = elapsed;
            const div = document.getElementById('laps');
            div.innerHTML = '<div><b>Split ' + lapCount + ':</b> ' + fmt(split) + ' (Total: ' + fmt(elapsed) + ')</div>' + div.innerHTML;
          }}
          function resetTimer() {{
            clearInterval(timerId);
            timerId = null;
            elapsed = 0; lastLapTime = 0; lapCount = 0; lastBeepIndex = 0;
            document.getElementById('clock').innerText = '00:00.0';
            document.getElementById('laps').innerHTML = '';
          }}
        </script>
        """
        components.html(timer_html, height=250)

    with sub_warmup:
        race_ev = st.selectbox("Category", ["Track (100m – 1600m)", "Distance & XC (3 Mile – Marathon)"])
        if "Track" in race_ev:
            steps = [
                "T-60 min: Hydrate (8–12 oz) & check spikes",
                "T-45 min: 10–12 min easy warm-up jog",
                "T-25 min: Dynamic drills (A-skips, B-skips, leg swings)",
                "T-15 min: Put on spikes + 4×100m strides",
                "T-5 min: Check in at clerk",
            ]
        else:
            steps = [
                "T-65 min: Walk key course turns & hydrate",
                "T-45 min: 12–15 min team warm-up jog",
                "T-25 min: Dynamic mobility drills",
                "T-15 min: Racing shoes + 4×100m strides",
                "T-5 min: Line up at start box",
            ]
        for idx, s in enumerate(steps):
            st.checkbox(s, key=f"wu_{race_ev}_{idx}")


# ---------------------------------------------------------
# App Initialization, Remember-Me Session & Executive Styling
# ---------------------------------------------------------
init_db()
inject_seo_metadata()

if "user" not in st.session_state:
    st.session_state["user"] = None
if "remember_token_to_save" not in st.session_state:
    st.session_state["remember_token_to_save"] = None
if "clear_remember_token" not in st.session_state:
    st.session_state["clear_remember_token"] = False
if "show_find_rival_hero" not in st.session_state:
    st.session_state["show_find_rival_hero"] = True
if "show_auth_box" not in st.session_state:
    st.session_state["show_auth_box"] = True
if "pending_rival" not in st.session_state:
    st.session_state["pending_rival"] = ""
if "pending_pr" not in st.session_state:
    st.session_state["pending_pr"] = ("1600m", "4:55")

url_rem_tok = st.query_params.get("rem", "").strip()
if not st.session_state["user"] and url_rem_tok:
    valid_u = verify_remember_token(url_rem_tok)
    if valid_u:
        st.session_state["user"] = valid_u
    try:
        del st.query_params["rem"]
    except Exception:
        pass

if st.session_state.get("clear_remember_token"):
    components.html(
        "<script>try{window.parent.localStorage.removeItem('rr_rem_tok');}catch(e){}</script>",
        height=0,
    )
    st.session_state["clear_remember_token"] = False
elif st.session_state.get("remember_token_to_save"):
    tok_js = json.dumps(st.session_state["remember_token_to_save"])
    components.html(
        f"<script>try{{window.parent.localStorage.setItem('rr_rem_tok', {tok_js});}}catch(e){{}}</script>",
        height=0,
    )
    st.session_state["remember_token_to_save"] = None
elif not st.session_state["user"] and not url_rem_tok:
    components.html(
        """
        <script>
          try {
            const tok = window.parent.localStorage.getItem('rr_rem_tok');
            if (tok) {
              const u = new URL(window.parent.location.href);
              if (!u.searchParams.get('rem')) {
                u.searchParams.set('rem', tok);
                window.parent.location.replace(u.toString());
              }
            }
          } catch(e) {}
        </script>
        """,
        height=0,
    )

query_crew = st.query_params.get("crew", "").strip()
if st.query_params.get("auth", "") == "1":
    st.session_state["show_auth_box"] = True

st.markdown(
    """
    <style>
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');

    html, body, [class*="css"] {
        font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;
    }
    .stApp, [data-testid="stAppViewContainer"], [data-testid="stHeader"], [data-testid="stSidebar"] {
        background-color: #0f172a !important;
        color: #f8fafc !important;
    }
    .stApp p, .stApp span, .stApp label, .stApp h1, .stApp h2, .stApp h3, .stApp h4,
    .stApp li, .stApp small, .stApp strong, .stApp em,
    .stApp div[data-testid="stCaptionContainer"],
    .stApp div[data-testid="stMetricValue"],
    .stApp div[data-testid="stMetricLabel"] {
        color: #f8fafc !important;
    }
    [data-testid="stAlert"] p,
    [data-testid="stAlert"] span,
    [data-testid="stAlert"] strong,
    [data-testid="stAlert"] em,
    [data-testid="stAlert"] div {
        color: #000000 !important;
    }
    .white-card,
    .white-card div,
    .white-card span,
    .white-card strong,
    .white-card a,
    .white-card p {
        color: #000000 !important;
    }
    [data-testid="stMetricValue"] {
        font-variant-numeric: tabular-nums;
        font-weight: 700 !important;
    }
    input, textarea, [data-baseweb="select"] > div, [data-baseweb="input"] > div {
        background-color: #1e293b !important;
        color: #f8fafc !important;
        border: 1px solid #334155 !important;
        border-radius: 6px !important;
    }
    [data-baseweb="popover"], [data-baseweb="menu"], ul[role="listbox"], li[role="option"] {
        background-color: #1e293b !important;
        color: #f8fafc !important;
    }
    li[role="option"]:hover {
        background-color: #334155 !important;
    }
    button[kind="secondary"], button[kind="primary"], [data-testid="stFormSubmitButton"] button,
    [data-testid="stDownloadButton"] button, [data-testid="stPopover"] button {
        background-color: #1e293b !important;
        color: #f8fafc !important;
        border: 1px solid #475569 !important;
        border-radius: 6px !important;
        font-weight: 600 !important;
    }
    button[kind="primary"], [data-testid="stFormSubmitButton"] button[kind="primary"] {
        background-color: #0284c7 !important;
        border-color: #0284c7 !important;
        color: #ffffff !important;
    }
    [data-testid="stExpander"], [data-testid="stForm"], [data-testid="stVerticalBlockBorderWrapper"] {
        background-color: #131c31 !important;
        border-color: #334155 !important;
        border-radius: 8px !important;
    }
    button[data-baseweb="tab"] p {
        color: #94a3b8 !important;
        font-weight: 500 !important;
    }
    button[data-baseweb="tab"][aria-selected="true"] p {
        color: #38bdf8 !important;
        font-weight: 700 !important;
    }
    code {
        background-color: #1e293b !important;
        color: #38bdf8 !important;
        border: 1px solid #334155;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

hdr_left, hdr_right = st.columns([4, 1.2])
with hdr_left:
    st.title("Running Rivals")
    st.caption("Match your PR. Race weekly mileage.")
with hdr_right:
    st.write("")
    active_webhook = ""
    if st.session_state["user"]:
        u_curr = st.session_state["user"]
        active_webhook = f"{SITE_URL}/webhook/watch?user={u_curr}&token={make_watch_token(u_curr)}"
    render_help_center(active_webhook)

# ---------------------------------------------------------
# Logged-Out Landing View
# ---------------------------------------------------------
if not st.session_state["user"]:
    match_col, auth_col = st.columns([1.15, 1.0])

    with match_col:
        with st.container(border=True):
            st.subheader("1. Find Your Rival")
            match_mode = st.radio(
                "Mode",
                ["Match by PR", "Search Name / School"],
                horizontal=True,
                key="guest_rival_mode",
            )

            if match_mode == "Match by PR":
                g_col0, g_col1, g_col2, g_col3 = st.columns([1.2, 0.9, 1.1, 1.1])
                with g_col0:
                    guest_city = st.text_input("City (optional)", placeholder="Ramona", key="guest_city_in")
                with g_col1:
                    guest_gender = st.selectbox("Division", ["M", "F"], key="guest_gen_sel")
                with g_col2:
                    guest_ev = st.selectbox("Event", STANDARD_EVENTS, index=5, key="guest_ev_sel")
                with g_col3:
                    default_guest_mark = DEFAULT_EVENT_MARKS.get(guest_ev, "4:55")
                    guest_pr = st.text_input("Your PR", value=default_guest_mark, key="guest_pr_in")

                guest_custom_ev_name = ""
                if guest_ev == "Custom":
                    guest_custom_ev_name = st.text_input("Event Name", placeholder="e.g., 3200m", key="guest_custom_ev_in")

                if st.button("Match Rival", type="primary", use_container_width=True):
                    with st.spinner("Matching..."):
                        sec_matches = search_athletic_net_section_rivals(
                            user_city=guest_city,
                            event_short=guest_ev,
                            user_pr_str=guest_pr,
                            gender=guest_gender,
                            custom_event_label=guest_custom_ev_name,
                        )
                    if sec_matches:
                        conn_g = get_db(sync_first=True)
                        cur_g = conn_g.cursor()
                        for m_item in sec_matches:
                            persist_real_athletic_net_rival(conn_g, cur_g, m_item, hash_password, safe_sync)
                        st.session_state["guest_candidate_list"] = sec_matches
                        st.session_state["guest_matched_rival"] = sec_matches[0]
                        st.session_state["pending_pr"] = (guest_ev, guest_pr)
                    else:
                        st.warning("No match found. Try searching by name or school.")

                if st.session_state.get("guest_candidate_list"):
                    cand_opts = [f"{c['username']} — {c['time']} ({c['school']})" for c in st.session_state["guest_candidate_list"]]
                    picked_idx = st.selectbox("Top Matches", range(len(cand_opts)), format_func=lambda i: cand_opts[i], key="guest_pick_closest_sel")
                    st.session_state["guest_matched_rival"] = st.session_state["guest_candidate_list"][picked_idx]

            else:
                m_c1, m_c2, m_c3 = st.columns([2.0, 0.9, 1.1])
                with m_c1:
                    manual_q = st.text_input("Name or School", placeholder="Grant Beasley, Poway...", key="guest_manual_q")
                with m_c2:
                    manual_gen = st.selectbox("Division", ["M", "F"], key="guest_manual_gen")
                with m_c3:
                    st.write("")
                    st.write("")
                    if st.button("Search", type="primary", use_container_width=True):
                        conn_g = get_db(sync_first=True)
                        cur_g = conn_g.cursor()
                        cur_g.execute(
                            "SELECT username, team, pr_1600, pr_5k FROM users WHERE COALESCE(is_ai_rival, 0) = 0 AND (username LIKE ? OR team LIKE ?) LIMIT 10",
                            (f"%{manual_q.strip()}%", f"%{manual_q.strip()}%"),
                        )
                        local_users = [
                            {
                                "username": r[0],
                                "team": r[1] or "Member",
                                "school": r[1] or "Running Rivals",
                                "section": "Community",
                                "event": "1600m / 5K",
                                "time": r[2] or r[3] or "Active",
                                "diff": 0.0,
                                "profile_url": SITE_URL,
                                "reason": f"Running Rivals member ({r[1] or 'Independent'}).",
                            }
                            for r in cur_g.fetchall()
                        ]
                        anet_hits = search_athletic_net_by_name_or_school(manual_q, gender=manual_gen)
                        for item in anet_hits:
                            persist_real_athletic_net_rival(conn_g, cur_g, item, hash_password, safe_sync)
                        combined_hits = local_users + anet_hits
                        if combined_hits:
                            st.session_state["guest_manual_hits"] = combined_hits
                            st.session_state["guest_matched_rival"] = combined_hits[0]
                        else:
                            st.info("No runner found. Try another name or school.")

                if st.session_state.get("guest_manual_hits"):
                    hit_labels = [f"{h['username']} ({h['school']} • {h['time']})" for h in st.session_state["guest_manual_hits"]]
                    sel_hit = st.selectbox("Select Rival", range(len(hit_labels)), format_func=lambda i: hit_labels[i], key="guest_manual_pick")
                    st.session_state["guest_matched_rival"] = st.session_state["guest_manual_hits"][sel_hit]

            matched = st.session_state.get("guest_matched_rival")
            if matched:
                st.session_state["pending_rival"] = matched["username"]
                profile_link = matched.get("profile_url", "https://www.athletic.net")
                gap_txt = f" • Gap: <strong>{matched['diff']:.2f}s</strong>" if matched.get("diff", 0) > 0 else ""
                st.markdown(
                    f"""
                    <div class="white-card" style="background-color: #FFFFFF; border: 1px solid #000000; border-radius: 8px; padding: 0.85rem 1rem; margin-top: 0.6rem;">
                        <div style="font-size: 1.05rem; font-weight: 700;">
                            Rival: <a href="{profile_link}" target="_blank" style="text-decoration: underline;">{matched['username']}</a> ({matched['school']})
                        </div>
                        <div style="font-size: 0.9rem; margin-top: 0.2rem;">
                            {matched['event']}: <strong>{matched['time']}</strong>{gap_txt}
                        </div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )

    with auth_col:
        with st.container(border=True):
            st.subheader("2. Start Racing")
            tab_signup, tab_login, tab_reset = st.tabs(["Create Account", "Sign In", "Reset Password"])

            with tab_signup:
                with st.form("signup_form"):
                    new_u = st.text_input("Username")
                    new_p = st.text_input("Password", type="password")
                    new_pin = st.text_input("4-Digit Recovery PIN", max_chars=6, placeholder="e.g., 1600")
                    new_team = st.text_input("Team or School (optional)", value=query_crew, placeholder="e.g., Ramona XC")
                    remember_signup = st.checkbox("Remember me for 30 days", value=True, key="rem_signup")
                    if st.form_submit_button("Create Account", type="primary", use_container_width=True):
                        if not new_u.strip() or not new_p:
                            st.error("Enter a username and password.")
                        elif len(new_pin.strip()) < 4:
                            st.error("Enter a 4-digit Recovery PIN.")
                        else:
                            conn = get_db(sync_first=True)
                            cur = conn.cursor()
                            cur.execute("SELECT username FROM users WHERE username = ?", (new_u.strip(),))
                            if cur.fetchone():
                                st.error("Username already taken.")
                            else:
                                locked_riv = (
                                    st.session_state["pending_rival"]
                                    if st.session_state["pending_rival"] != new_u.strip()
                                    else ""
                                )
                                init_rivals_json = json.dumps([locked_riv]) if locked_riv else "[]"
                                p_ev, p_val = st.session_state["pending_pr"]
                                db_col = EVENT_TO_DB_COL.get(p_ev, "pr_1600")
                                cur.execute(
                                    f"INSERT INTO users (username, password_hash, recovery_pin_hash, team, rival, rivals_list, {db_col}) "
                                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                                    (
                                        new_u.strip(),
                                        hash_password(new_p),
                                        hash_password(new_pin.strip()),
                                        new_team.strip(),
                                        locked_riv,
                                        init_rivals_json,
                                        p_val,
                                    ),
                                )
                                conn.commit()
                                auto_sync_athlete_prs(conn, cur, new_u.strip(), school_hint=new_team.strip(), force=False, respect_manual_lock=True)
                                safe_sync(conn)
                                st.session_state["user"] = new_u.strip()
                                if remember_signup:
                                    st.session_state["remember_token_to_save"] = make_remember_token(new_u.strip())
                                st.rerun()

            with tab_login:
                with st.form("login_form"):
                    u_in = st.text_input("Username")
                    p_in = st.text_input("Password", type="password")
                    remember_login = st.checkbox("Remember me for 30 days", value=True, key="rem_login")
                    if st.form_submit_button("Sign In", type="primary", use_container_width=True):
                        conn = get_db(sync_first=True)
                        cur = conn.cursor()
                        cur.execute(
                            "SELECT username, password_hash FROM users WHERE username = ?",
                            (u_in.strip(),),
                        )
                        row = cur.fetchone()
                        if row and verify_password(p_in, row[1]):
                            logged_u = row[0]
                            if not str(row[1]).startswith("pbkdf2$"):
                                cur.execute(
                                    "UPDATE users SET password_hash = ? WHERE username = ?",
                                    (hash_password(p_in), logged_u),
                                )
                            if st.session_state["pending_rival"] and st.session_state["pending_rival"] != logged_u:
                                cur.execute(
                                    "UPDATE users SET rival = ? WHERE username = ?",
                                    (st.session_state["pending_rival"], logged_u),
                                )
                            conn.commit()
                            safe_sync(conn)
                            st.session_state["user"] = logged_u
                            if remember_login:
                                st.session_state["remember_token_to_save"] = make_remember_token(logged_u)
                            else:
                                st.session_state["clear_remember_token"] = True
                            st.rerun()
                        else:
                            st.error("Invalid username or password.")

            with tab_reset:
                with st.form("reset_pw_form"):
                    r_u = st.text_input("Username")
                    r_pin = st.text_input("Recovery PIN", type="password", max_chars=6)
                    r_new_p = st.text_input("New Password", type="password")
                    if st.form_submit_button("Reset Password", type="primary", use_container_width=True):
                        conn = get_db(sync_first=True)
                        cur = conn.cursor()
                        cur.execute(
                            "SELECT username, COALESCE(recovery_pin_hash, '') FROM users WHERE username = ?",
                            (r_u.strip(),),
                        )
                        r_row = cur.fetchone()
                        if not r_row or not r_row[1]:
                            st.error("Account not found or no PIN set.")
                        elif not verify_password(r_pin.strip(), r_row[1]):
                            st.error("Incorrect Recovery PIN.")
                        elif len(r_new_p) < 4:
                            st.error("Password must be at least 4 characters.")
                        else:
                            cur.execute(
                                "UPDATE users SET password_hash = ? WHERE username = ?",
                                (hash_password(r_new_p), r_row[0]),
                            )
                            conn.commit()
                            safe_sync(conn)
                            st.success("Password updated! Switch to Sign In.")

    st.divider()
    left_col, right_col = st.columns([1.05, 1.15])

    with left_col:
        conn = get_db()
        cur = conn.cursor()
        if query_crew:
            st.subheader(f"{query_crew} Leaderboard")
            cur.execute("""
                SELECT u.username, u.team, COALESCE(SUM(r.miles), 0) as total_miles, COUNT(r.id) as run_count
                FROM users u
                LEFT JOIN runs r ON u.username = r.username
                WHERE u.team = ?
                GROUP BY u.username, u.team
                ORDER BY total_miles DESC
                LIMIT 15
            """, (query_crew,))
        else:
            st.subheader("Leaderboard")
            cur.execute("""
                SELECT u.username, u.team, COALESCE(SUM(r.miles), 0) as total_miles, COUNT(r.id) as run_count
                FROM users u
                LEFT JOIN runs r ON u.username = r.username
                WHERE COALESCE(u.is_ai_rival, 0) = 0
                GROUP BY u.username, u.team
                ORDER BY total_miles DESC
                LIMIT 10
            """)

        leaders = cur.fetchall()
        if leaders:
            df_lead = pd.DataFrame(leaders, columns=["Athlete", "Team", "Miles", "Runs"])
            df_lead["Miles"] = df_lead["Miles"].round(1)
            st.dataframe(df_lead, use_container_width=True, hide_index=True)
        else:
            st.markdown(
                """
                <div class="white-card" style="background-color: #FFFFFF; border: 1px solid #000000; border-radius: 6px; padding: 0.75rem 1rem; font-weight: 500;">
                    Create an account to claim #1 on the leaderboard.
                </div>
                """,
                unsafe_allow_html=True,
            )

    with right_col:
        st.subheader("Recent Runs")
        cur.execute("""
            SELECT r.username, u.team, r.run_date, r.miles, r.minutes, r.notes, COALESCE(r.photo_b64, '')
            FROM runs r
            JOIN users u ON r.username = u.username
            WHERE COALESCE(r.is_public, 1) = 1
            ORDER BY r.run_date DESC, r.id DESC
            LIMIT 5
        """)
        pub_posts = cur.fetchall()
        if pub_posts:
            for p_user, p_team, p_dt, p_mi, p_min, p_note, p_photo in pub_posts:
                p_pace = format_seconds_to_pace((float(p_min) * 60.0) / max(float(p_mi), 0.01))
                with st.container(border=True):
                    st.markdown(f"**{p_user}** {f'({p_team})' if p_team else ''}  •  `{p_dt}`")
                    st.caption(f"{p_mi} mi in {p_min} min ({p_pace}/mi)")
                    if p_note:
                        st.write(p_note)
                    if p_photo:
                        st.image(base64.b64decode(p_photo), use_container_width=True)
        else:
            st.caption("No runs posted yet.")

    with st.expander("Pace, VDOT & Track Tools", expanded=False):
        render_splits_and_vdot_tools()

    st.divider()
    st.caption(f"Running Rivals • {SITE_DISPLAY}")
    st.stop()
# ---------------------------------------------------------
# Logged-In Athlete Dashboard
# ---------------------------------------------------------
username = st.session_state["user"]
conn = get_db(sync_first=True)
cur = conn.cursor()

cur.execute(
    "SELECT team, pr_100, pr_200, pr_400, pr_800, pr_1200, pr_1600, pr_3mi, pr_5k, pr_half, pr_marathon, "
    "pr_custom_event, pr_custom_time, rival, COALESCE(rivals_list, '[]'), COALESCE(contest_mode, 'Weekly Mileage'), weekly_goal, goal_race_name, goal_race_date "
    "FROM users WHERE username = ?",
    (username,),
)
user_profile = cur.fetchone() or ("", "", "", "", "", "", "", "", "", "", "", "", "", "", "[]", "Weekly Mileage", 25.0, "", "")
(
    user_team,
    pr_100,
    pr_200,
    pr_400,
    pr_800,
    pr_1200,
    pr_1600,
    pr_3mi,
    pr_5k,
    pr_half,
    pr_marathon,
    pr_custom_event,
    pr_custom_time,
    user_rival,
    rivals_list_raw,
    contest_mode,
    weekly_goal,
    goal_race_name,
    goal_race_date,
) = user_profile
weekly_goal = float(weekly_goal) if weekly_goal else 25.0
if contest_mode not in CONTEST_MODES:
    contest_mode = "Weekly Mileage"

try:
    rivals_roster = [r for r in json.loads(rivals_list_raw or "[]") if r and r != username]
except Exception:
    rivals_roster = []
if user_rival and user_rival not in rivals_roster and user_rival != username:
    rivals_roster.insert(0, user_rival)
rivals_roster = rivals_roster[:3]

my_all_prs = {
    "100m": pr_100 or "",
    "200m": pr_200 or "",
    "400m": pr_400 or "",
    "800m": pr_800 or "",
    "1200m": pr_1200 or "",
    "1600m": pr_1600 or "",
    "3 Mile": pr_3mi or "",
    "5K": pr_5k or "",
    "Half Marathon": pr_half or "",
    "Marathon": pr_marathon or "",
    "Custom": pr_custom_time or "",
}

cur.execute(
    "SELECT id, run_date, miles, minutes, notes, shoe, start_lat, start_lon, end_lat, end_lon, rpe, soreness, elev_gain_ft, surface, COALESCE(route_coords, '') "
    "FROM runs WHERE username = ? ORDER BY run_date DESC, id DESC",
    (username,),
)
my_runs = cur.fetchall()

cur.execute("SELECT id, shoe_name, initial_miles FROM shoes WHERE username = ?", (username,))
my_shoes = cur.fetchall()

cur.execute("SELECT following FROM follows WHERE follower = ?", (username,))
following_set = {r[0] for r in cur.fetchall()}

cur.execute("SELECT follower FROM follows WHERE following = ?", (username,))
followers_set = {r[0] for r in cur.fetchall()}

streak_days = calculate_streak([r[1] for r in my_runs])
total_miles = round(sum(float(r[2]) for r in my_runs), 1)
earned_badges = compute_earned_badges(total_miles, streak_days, len(my_runs))

today_dt = get_local_today()
week_start = get_week_start(today_dt)
week_miles = round(
    sum(float(r[2]) for r in my_runs if parse_run_date_safe(r[1]) >= week_start),
    1,
)
my_active_days_wk = len({parse_run_date_safe(r[1]) for r in my_runs if parse_run_date_safe(r[1]) >= week_start})
my_best_pts_wk = compute_best_weekly_effort_points([(r[1], r[2], r[3]) for r in my_runs], week_start)
last_7d_miles, chronic_wk_avg, acwr_ratio = compute_acwr(my_runs, today_dt)

# Multi-Rival Active Switcher
active_rival = user_rival
if len(rivals_roster) > 1:
    sw_c1, _ = st.columns([2.2, 2.8])
    with sw_c1:
        active_rival = st.selectbox(
            "Active Rival (Roster)",
            rivals_roster,
            index=rivals_roster.index(user_rival) if user_rival in rivals_roster else 0,
            key="dash_rival_switcher",
        )
        if active_rival != user_rival:
            cur.execute("UPDATE users SET rival = ? WHERE username = ?", (active_rival, username))
            conn.commit()
            safe_sync(conn)
            st.rerun()

rival_week_miles = 0.0
rival_active_days_wk = 0
rival_best_pts_wk = 0.0
rival_total_miles = 0.0
rival_streak = 0
rival_team_display = ""
riv_runs_all = []
rival_ghost_options = {}

if active_rival:
    auto_sync_athlete_prs(conn, cur, active_rival, force=False, respect_manual_lock=True)
    cur.execute(
        "SELECT team, pr_100, pr_200, pr_400, pr_800, pr_1200, pr_1600, pr_3mi, pr_5k, pr_half, pr_marathon "
        "FROM users WHERE username = ?",
        (active_rival,),
    )
    rt_row = cur.fetchone()
    if rt_row:
        rival_team_display = rt_row[0] or ""
        riv_pr_fields = [
            ("100m", rt_row[1], 100.0),
            ("200m", rt_row[2], 200.0),
            ("400m", rt_row[3], 400.0),
            ("800m", rt_row[4], 800.0),
            ("1200m", rt_row[5], 1200.0),
            ("1600m", rt_row[6], 1600.0),
            ("3 Mile", rt_row[7], 4828.03),
            ("5K", rt_row[8], 5000.0),
            ("Half Marathon", rt_row[9], 21097.5),
            ("Marathon", rt_row[10], 42195.0),
        ]
        for ev_label, mark_val, dist_m in riv_pr_fields:
            sec_val = parse_time_to_seconds(mark_val)
            if sec_val and sec_val > 0:
                lap_400 = (sec_val / dist_m) * 400.0
                rival_ghost_options[f"{active_rival} {ev_label} ({mark_val} → {lap_400:.1f}s/400m)"] = lap_400

    cur.execute("SELECT run_date, miles, minutes FROM runs WHERE username = ?", (active_rival,))
    riv_runs_all = cur.fetchall()
    rival_total_miles = round(sum(float(x[1]) for x in riv_runs_all), 1)
    rival_streak = calculate_streak([x[0] for x in riv_runs_all])
    rival_week_miles = round(
        sum(float(x[1]) for x in riv_runs_all if parse_run_date_safe(x[0]) >= week_start),
        1,
    )
    rival_active_days_wk = len({parse_run_date_safe(x[0]) for x in riv_runs_all if parse_run_date_safe(x[0]) >= week_start})
    rival_best_pts_wk = compute_best_weekly_effort_points(riv_runs_all, week_start)

team_wod_row = None
if user_team:
    cur.execute(
        "SELECT title, miles, minutes, surface, rpe, notes, posted_by, updated_at FROM team_wod WHERE team = ?",
        (user_team,),
    )
    team_wod_row = cur.fetchone()

has_weekly_crown = False
crew_weekly_leader = ""
if user_team:
    cur.execute("SELECT username FROM users WHERE team = ?", (user_team,))
    crew_members = [x[0] for x in cur.fetchall()]
    best_wk = -1.0
    for cm in crew_members:
        cur.execute("SELECT run_date, miles FROM runs WHERE username = ?", (cm,))
        cm_wk = sum(float(x[1]) for x in cur.fetchall() if parse_run_date_safe(x[0]) >= week_start)
        if cm_wk > best_wk and cm_wk > 0:
            best_wk = cm_wk
            crew_weekly_leader = cm
    if crew_weekly_leader == username:
        has_weekly_crown = True

top_l, top_r = st.columns([4, 1])
with top_l:
    crown_badge = " • Team Leader" if has_weekly_crown else ""
    st.markdown(
        f"### **{username}** {f'({user_team})' if user_team else ''}{crown_badge}  "
        f"<span style='font-size:0.85rem; color:#94a3b8;'>• {len(followers_set)} Followers • {len(following_set)} Following</span>",
        unsafe_allow_html=True,
    )
    if earned_badges:
        st.caption("Badges: " + " • ".join(earned_badges))
with top_r:
    if st.button("Sign Out", use_container_width=True):
        st.session_state["user"] = None
        st.session_state["clear_remember_token"] = True
        st.rerun()

if active_rival:
    cross_tag = f" ({rival_team_display})" if rival_team_display else ""
    w_cnt, l_cnt, t_cnt = compute_rivalry_series_record(my_runs, riv_runs_all, today_dt)

    if contest_mode == "Active Days":
        my_val_disp = f"{my_active_days_wk}d"
        riv_val_disp = f"{rival_active_days_wk}d"
        diff_val = my_active_days_wk - rival_active_days_wk
        unit_suffix = "d"
        combined_score = max(my_active_days_wk + rival_active_days_wk, 1)
        my_share = min(max(my_active_days_wk / combined_score, 0.05), 0.95) if (my_active_days_wk > 0 or rival_active_days_wk > 0) else 0.5
    elif contest_mode == "Best Effort Points":
        my_val_disp = f"{my_best_pts_wk} pts"
        riv_val_disp = f"{rival_best_pts_wk} pts"
        diff_val = round(my_best_pts_wk - rival_best_pts_wk, 1)
        unit_suffix = " pts"
        combined_score = max(my_best_pts_wk + rival_best_pts_wk, 1.0)
        my_share = min(max(my_best_pts_wk / combined_score, 0.05), 0.95) if (my_best_pts_wk > 0 or rival_best_pts_wk > 0) else 0.5
    else:
        my_val_disp = f"{week_miles} mi"
        riv_val_disp = f"{rival_week_miles} mi"
        diff_val = round(week_miles - rival_week_miles, 1)
        unit_suffix = " mi"
        combined_score = max(week_miles + rival_week_miles, 0.1)
        my_share = min(max(week_miles / combined_score, 0.05), 0.95) if (week_miles > 0 or rival_week_miles > 0) else 0.5

    if diff_val > 0:
        status_txt = f"Ahead by {diff_val}{unit_suffix}"
    elif diff_val < 0:
        status_txt = f"Behind by {abs(diff_val)}{unit_suffix}"
    else:
        status_txt = "Tied"

    st.markdown(
        f"""
        <div class="white-card" style="background-color: #FFFFFF; border: 1px solid #000000; border-radius: 8px; padding: 0.75rem 1rem; margin: 0.4rem 0; display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 0.5rem;">
            <span style="font-weight: 700; font-size: 1rem;">
                [{contest_mode}] You ({my_val_disp}) vs. {active_rival}{cross_tag} ({riv_val_disp})
            </span>
            <span style="font-size: 0.9rem;">
                {status_txt} • Series: {w_cnt}W-{l_cnt}L-{t_cnt}T
            </span>
        </div>
        """,
        unsafe_allow_html=True,
    )
    st.progress(my_share)

    my_last_wk, riv_last_wk = compute_last_week_recap(my_runs, riv_runs_all, today_dt)
    if today_dt.weekday() <= 2 and (my_last_wk > 0 or riv_last_wk > 0):
        recap_gap = round(abs(my_last_wk - riv_last_wk), 1)
        if my_last_wk > riv_last_wk:
            recap_headline = f"Last Week Winner: You beat {active_rival} ({my_last_wk} mi vs. {riv_last_wk} mi, +{recap_gap} mi)!"
        elif riv_last_wk > my_last_wk:
            recap_headline = f"Last Week Recap: {active_rival} edged you ({riv_last_wk} mi vs. {my_last_wk} mi, -{recap_gap} mi)."
        else:
            recap_headline = f"Last Week Recap: Dead tie with {active_rival} at {my_last_wk} mi each!"

        rc_left, rc_right = st.columns([3.5, 1.2])
        with rc_left:
            st.success(recap_headline)
        with rc_right:
            recap_png = generate_story_card_png(
                "WEEKLY RIVALRY RECAP",
                f"{username} vs. {active_rival}",
                [
                    (username, f"{my_last_wk} miles"),
                    (active_rival, f"{riv_last_wk} miles"),
                    ("Series Record", f"{w_cnt}W - {l_cnt}L - {t_cnt}T"),
                ],
            )
            if recap_png:
                st.download_button(
                    label="Share Recap PNG",
                    data=recap_png,
                    file_name=f"rivalry_recap_{username}_vs_{active_rival}.png",
                    mime="image/png",
                    use_container_width=True,
                )

    cur.execute(
        "SELECT message FROM nudges WHERE sender = ? AND receiver = ? ORDER BY id DESC LIMIT 1",
        (active_rival, username),
    )
    latest_taunt_row = cur.fetchone()
    if latest_taunt_row:
        st.warning(f"**From {active_rival}:** _{latest_taunt_row[0]}_")
else:
    st.info("No rival locked in yet. Open the **Rivals** tab to pick up to 3 rivals.")

if acwr_ratio > 1.5 and last_7d_miles >= 15.0:
    st.warning(
        f"**Training Load Alert:** 7-day mileage (`{last_7d_miles} mi`) is `{acwr_ratio}x` your 4-week average (`{chronic_wk_avg} mi/wk`). Ease back to prevent injury."
    )
elif len(my_runs) >= 3:
    last_three_rpe = [int(r[10] or 5) for r in my_runs[:3]]
    if all(x >= 8 for x in last_three_rpe):
        st.warning("**Recovery Tip:** Last 3 runs were 8+ RPE. Take an easy recovery day.")

if goal_race_name and goal_race_date:
    try:
        r_dt = parse_run_date_safe(goal_race_date)
        days_left = (r_dt - today_dt).days
        if days_left >= 0:
            taper_mult = 0.6 if days_left <= 7 else (0.8 if days_left <= 14 else 1.0)
            target_taper_mi = round(weekly_goal * taper_mult, 1)
            st.info(f"**{goal_race_name}** in **{days_left} days** ({r_dt}) • Target this week: **{target_taper_mi} mi**")
    except Exception:
        pass

k1, k2, k3, k4 = st.columns(4)
k1.metric("Streak", f"{streak_days}d")
k2.metric("This Week", f"{week_miles} / {weekly_goal:.0f} mi")
k3.metric("Total Miles", f"{total_miles} mi")
k4.metric("Rival", active_rival if active_rival else "None")

prog_pct = min(week_miles / max(weekly_goal, 1.0), 1.0)
st.progress(prog_pct, text=f"Weekly Goal: {int(prog_pct * 100)}%")

# ---------------------------------------------------------
# Mobile-Friendly 7-Tab Navigation
# ---------------------------------------------------------
tab_rival, tab_log, tab_feed, tab_board, tab_converter, tab_gear, tab_calc = st.tabs([
    "Rivals",
    "Log Run",
    "Feed & Social",
    "Standings",
    "Converter",
    "PRs & Gear",
    "Tools",
])

# ---------------------------------------------------------
# Tab 1: Multi-Rival Roster, Auto-Synced PRs & Manual Override
# ---------------------------------------------------------
with tab_rival:
    st.subheader("Weekly Contest Format")
    cm_c1, cm_c2 = st.columns([3.0, 1.0])
    with cm_c1:
        selected_contest_mode = st.selectbox(
            "Race your rival by:",
            CONTEST_MODES,
            index=CONTEST_MODES.index(contest_mode),
            help="Weekly Mileage = total miles | Active Days = days with a logged run | Best Effort Points = highest 1000-pt performance score this week.",
        )
    with cm_c2:
        st.write("")
        st.write("")
        if st.button("Save Mode", use_container_width=True):
            cur.execute("UPDATE users SET contest_mode = ? WHERE username = ?", (selected_contest_mode, username))
            conn.commit()
            safe_sync(conn)
            st.success(f"Set to {selected_contest_mode}!")
            st.rerun()

    if rivals_roster:
        st.markdown("**Your Rivalry Roster (Up to 3 Rivals)**")
        rc_cols = st.columns(len(rivals_roster))
        for idx, r_item in enumerate(rivals_roster):
            with rc_cols[idx]:
                with st.container(border=True):
                    is_primary = r_item == active_rival
                    st.markdown(f"**{r_item}** {'(Active)' if is_primary else ''}")
                    b_a, b_b = st.columns(2)
                    with b_a:
                        if not is_primary and st.button("Focus", key=f"focus_riv_{idx}", use_container_width=True):
                            cur.execute("UPDATE users SET rival = ? WHERE username = ?", (r_item, username))
                            conn.commit()
                            safe_sync(conn)
                            st.rerun()
                    with b_b:
                        if st.button("Remove", key=f"rem_riv_{idx}", use_container_width=True):
                            updated_roster = [x for x in rivals_roster if x != r_item]
                            new_primary = updated_roster[0] if updated_roster else ""
                            cur.execute(
                                "UPDATE users SET rival = ?, rivals_list = ? WHERE username = ?",
                                (new_primary, json.dumps(updated_roster), username),
                            )
                            conn.commit()
                            safe_sync(conn)
                            st.rerun()

    st.divider()
    st.subheader("Find or Add Rival")
    logged_match_mode = st.radio(
        "Mode",
        ["Match by PR", "Search Name / School"],
        horizontal=True,
        key="logged_rival_mode",
    )

    if logged_match_mode == "Match by PR":
        r_c1, r_c2, r_c3, r_c4 = st.columns([1.2, 0.9, 1.1, 1.1])
        with r_c1:
            logged_city = st.text_input("City (optional)", placeholder="Ramona", key="logged_city_in")
        with r_c2:
            logged_gender = st.selectbox("Division", ["M", "F"], key="logged_gen_sel")
        with r_c3:
            logged_ev = st.selectbox("Event", STANDARD_EVENTS, index=5, key="logged_ev_sel")
        with r_c4:
            st.write("")
            st.write("")
            if st.button("Find Rival", type="primary", use_container_width=True):
                target_pr = my_all_prs.get(logged_ev, "") or DEFAULT_EVENT_MARKS.get(logged_ev, "4:55")
                with st.spinner("Matching & syncing verified Athletic.net PRs..."):
                    found = search_athletic_net_section_rivals(
                        user_city=logged_city,
                        event_short=logged_ev,
                        user_pr_str=target_pr,
                        gender=logged_gender,
                        custom_event_label=pr_custom_event if logged_ev == "Custom" else "",
                    )
                if found:
                    for item in found:
                        persist_real_athletic_net_rival(conn, cur, item, hash_password, safe_sync)
                    st.session_state["section_rival_matches"] = found
                    st.session_state["suggested_rival"] = found[0]
                    st.session_state["rival_filter_input"] = ""
                    st.session_state["rival_selectbox"] = f"{found[0]['username']} ({found[0]['team']})"
                    st.rerun()
                else:
                    st.info("No match found. Pick from the directory below.")
    else:
        sm1, sm2, sm3 = st.columns([2.0, 0.9, 1.1])
        with sm1:
            logged_manual_q = st.text_input("Name or School", placeholder="Grant Beasley, Poway...", key="logged_manual_q")
        with sm2:
            logged_manual_gen = st.selectbox("Division", ["M", "F"], key="logged_manual_gen")
        with sm3:
            st.write("")
            st.write("")
            if st.button("Search", type="primary", use_container_width=True):
                with st.spinner("Searching Athletic.net..."):
                    hits = search_athletic_net_by_name_or_school(logged_manual_q, gender=logged_manual_gen)
                if hits:
                    for item in hits:
                        persist_real_athletic_net_rival(conn, cur, item, hash_password, safe_sync)
                    st.session_state["section_rival_matches"] = hits[:3]
                    st.session_state["suggested_rival"] = hits[0]
                    st.session_state["rival_filter_input"] = ""
                    st.session_state["rival_selectbox"] = f"{hits[0]['username']} ({hits[0]['team']})"
                    st.rerun()
                else:
                    st.info("No athlete found for that search.")

    if st.session_state.get("section_rival_matches"):
        st.markdown("**Top Matches**")
        m_cols = st.columns(len(st.session_state["section_rival_matches"]))
        for idx, cand in enumerate(st.session_state["section_rival_matches"]):
            with m_cols[idx]:
                with st.container(border=True):
                    st.markdown(f"**[{cand['username']}]({cand['profile_url']})**")
                    st.caption(cand["school"])
                    delta_txt = f"{cand['diff']:.2f}s gap" if cand.get("diff", 0) > 0 else "Matched"
                    st.metric(cand["event"], cand["time"], delta=delta_txt)
                    if st.button(f"Select {cand['username'].split()[0]}", key=f"sel_sec_riv_{idx}", use_container_width=True):
                        st.session_state["suggested_rival"] = cand
                        st.session_state["rival_selectbox"] = f"{cand['username']} ({cand['team']})"
                        st.rerun()

    cur.execute(
        "SELECT username, team FROM users WHERE username != ? AND COALESCE(is_ai_rival, 0) = 0 ORDER BY username ASC",
        (username,),
    )
    all_other_rows = cur.fetchall()

    if "suggested_rival" in st.session_state:
        sug = st.session_state["suggested_rival"]
        st.info(f"**Ready to add:** **{sug['username']}** ({sug['school']}) — Click **Add to Rivalry Roster** below.")

    if all_other_rows:
        search_col, pick_col, lock_col = st.columns([1.2, 2.0, 1.2])
        with search_col:
            rival_filter_txt = st.text_input("Filter", placeholder="Name or school", key="rival_filter_input")

        filtered_others = [
            (u, t) for u, t in all_other_rows
            if not rival_filter_txt.strip()
            or rival_filter_txt.strip().lower() in u.lower()
            or rival_filter_txt.strip().lower() in (t or "").lower()
        ]
        if not filtered_others:
            filtered_others = all_other_rows

        option_labels = [f"{u} ({t if t else 'Open'})" for u, t in filtered_others]
        option_usernames = [u for u, _ in filtered_others]

        if "rival_selectbox" in st.session_state and st.session_state["rival_selectbox"] not in option_labels:
            del st.session_state["rival_selectbox"]

        default_idx = option_usernames.index(active_rival) if active_rival in option_usernames else 0

        with pick_col:
            chosen_label = st.selectbox("Select Athlete", option_labels, index=default_idx, key="rival_selectbox")
            chosen_rival = option_usernames[option_labels.index(chosen_label)]

        with lock_col:
            st.write("")
            st.write("")
            if st.button("Add to Rivalry Roster", type="primary", use_container_width=True):
                auto_sync_athlete_prs(conn, cur, chosen_rival, force=False, respect_manual_lock=True)
                updated_roster = [chosen_rival] + [x for x in rivals_roster if x != chosen_rival]
                updated_roster = updated_roster[:3]
                cur.execute(
                    "UPDATE users SET rival = ?, rivals_list = ? WHERE username = ?",
                    (chosen_rival, json.dumps(updated_roster), username),
                )
                conn.commit()
                safe_sync(conn)
                if "suggested_rival" in st.session_state:
                    del st.session_state["suggested_rival"]
                st.success(f"Added {chosen_rival} to your Rivalry Roster!")
                st.rerun()

        cur.execute(
            "SELECT team, pr_100, pr_200, pr_400, pr_800, pr_1200, pr_1600, pr_3mi, pr_5k, pr_half, pr_marathon, pr_custom_time, COALESCE(last_pr_sync, '') "
            "FROM users WHERE username = ?",
            (chosen_rival,),
        )
        riv_prof = cur.fetchone() or ("", "", "", "", "", "", "", "", "", "", "", "", "")
        riv_team = riv_prof[0]
        riv_last_sync = riv_prof[12]
        riv_prs_map = {
            "100m": riv_prof[1],
            "200m": riv_prof[2],
            "400m": riv_prof[3],
            "800m": riv_prof[4],
            "1200m": riv_prof[5],
            "1600m": riv_prof[6],
            "3 Mile": riv_prof[7],
            "5K": riv_prof[8],
            "Half Marathon": riv_prof[9],
            "Marathon": riv_prof[10],
            "Custom": riv_prof[11],
        }

        cur.execute("SELECT run_date, miles FROM runs WHERE username = ?", (chosen_rival,))
        r_runs = cur.fetchall()
        r_miles = round(sum(float(x[1]) for x in r_runs), 1)
        r_wk_miles = round(sum(float(x[1]) for x in r_runs if parse_run_date_safe(x[0]) >= week_start), 1)
        r_streak = calculate_streak([x[0] for x in r_runs])

        c_me, c_them = st.columns(2)
        with c_me:
            with st.container(border=True):
                st.markdown(f"**{username}** ({user_team or 'Open'})")
                st.caption(f"Week: {week_miles} mi • Total: {total_miles} mi • Streak: {streak_days}d")
        with c_them:
            with st.container(border=True):
                st.markdown(f"**{chosen_rival}** ({riv_team or 'Open'})")
                st.caption(f"Week: {r_wk_miles} mi • Total: {r_miles} mi • Streak: {r_streak}d")

        pr_hdr_l, pr_hdr_r = st.columns([3.0, 1.5])
        with pr_hdr_l:
            st.markdown("**PR Comparison (Auto-Synced)**")
            if riv_last_sync:
                st.caption(f"Last synced: {riv_last_sync[:10]}")
        with pr_hdr_r:
            if st.button("Sync Rival PRs Now", key="btn_force_sync_rival", use_container_width=True):
                with st.spinner(f"Fetching latest Athletic.net PRs for {chosen_rival}..."):
                    synced_marks = auto_sync_athlete_prs(
                        conn,
                        cur,
                        chosen_rival,
                        school_hint=riv_team or "",
                        force=True,
                        respect_manual_lock=False,
                    )
                    safe_sync(conn)
                if synced_marks:
                    st.success(f"Synced {len(synced_marks)} PRs for {chosen_rival}!")
                else:
                    st.info("No newer marks found on Athletic.net.")
                st.rerun()

        tape_rows = []
        for ev_lbl in STANDARD_EVENTS:
            my_mark = my_all_prs.get(ev_lbl, "")
            riv_mark = riv_prs_map.get(ev_lbl, "")
            if not my_mark and not riv_mark and ev_lbl not in ("1600m", "3 Mile", "5K"):
                continue
            s_me = parse_time_to_seconds(my_mark)
            s_riv = parse_time_to_seconds(riv_mark)
            if s_me and s_riv:
                adv = username if s_me < s_riv else (chosen_rival if s_riv < s_me else "Tie")
            elif s_me:
                adv = username
            elif s_riv:
                adv = chosen_rival
            else:
                adv = "—"
            display_ev = f"Custom ({pr_custom_event})" if (ev_lbl == "Custom" and pr_custom_event) else ev_lbl
            tape_rows.append({"Event": display_ev, username: my_mark or "—", chosen_rival: riv_mark or "—", "Leader": adv})
        st.dataframe(pd.DataFrame(tape_rows), use_container_width=True, hide_index=True)

        with st.expander("Manually Edit Rival's PR", expanded=False):
            with st.form("fix_rival_pr_form"):
                fix_ev = st.selectbox("Event", [e for e in STANDARD_EVENTS if e != "Custom"], index=5)
                fix_mark = st.text_input("Verified PR Mark", placeholder="e.g., 4:34.20")
                if st.form_submit_button("Save Rival PR"):
                    if fix_mark.strip():
                        col_name = EVENT_TO_DB_COL.get(fix_ev, "pr_1600")
                        cur.execute(
                            f"UPDATE users SET {col_name} = ?, pr_locked = 1 WHERE username = ?",
                            (fix_mark.strip(), chosen_rival),
                        )
                        conn.commit()
                        safe_sync(conn)
                        st.success(f"Updated {chosen_rival}'s {fix_ev} PR to {fix_mark.strip()}!")
                        st.rerun()

        with st.expander("Send Challenge or Share Matchup Card", expanded=False):
            g1, g2 = st.columns(2)
            challenge_to_send = None
            with g1:
                if st.button("Challenge Weekly Mileage", use_container_width=True):
                    challenge_to_send = f"Beat my weekly mileage ({week_miles} mi) before Sunday!"
            with g2:
                if st.button("Challenge Daily Streak", use_container_width=True):
                    challenge_to_send = f"Streak check: {username} ({streak_days}d) vs. {chosen_rival} ({r_streak}d)."

            if challenge_to_send:
                cur.execute(
                    "INSERT INTO nudges (sender, receiver, message, created_at) VALUES (?, ?, ?, ?)",
                    (username, chosen_rival, challenge_to_send, get_local_now().strftime("%Y-%m-%d %H:%M")),
                )
                conn.commit()
                safe_sync(conn)
                st.success(f"Sent to {chosen_rival}.")
                st.rerun()

            with st.form("nudge_form"):
                nudge_msg = st.text_input("Custom Message", value=f"Logged today's run—your move, {chosen_rival}.")
                if st.form_submit_button("Send"):
                    cur.execute(
                        "INSERT INTO nudges (sender, receiver, message, created_at) VALUES (?, ?, ?, ?)",
                        (username, chosen_rival, nudge_msg.strip(), get_local_now().strftime("%Y-%m-%d %H:%M")),
                    )
                    conn.commit()
                    safe_sync(conn)
                    st.success("Sent!")
                    st.rerun()

            story_bytes = generate_story_card_png(
                "RUNNING RIVALS",
                f"{username} vs. {chosen_rival}",
                [
                    (f"{username} ({user_team or 'Open'})", f"{week_miles} mi wk  |  {total_miles} mi total ({streak_days}d streak)"),
                    (f"{chosen_rival} ({riv_team or 'Open'})", f"{r_wk_miles} mi wk  |  {r_miles} mi total ({r_streak}d streak)"),
                    ("Weekly Lead", f"{username} +{round(week_miles - r_wk_miles, 1)} mi" if week_miles >= r_wk_miles else f"{chosen_rival} +{round(r_wk_miles - week_miles, 1)} mi"),
                ],
            )
            if story_bytes:
                st.download_button(
                    label="Download Story Card (PNG)",
                    data=story_bytes,
                    file_name=f"running_rivals_{username}_vs_{chosen_rival}.png",
                    mime="image/png",
                )

    cur.execute("SELECT sender, message, created_at FROM nudges WHERE receiver = ? ORDER BY id DESC LIMIT 5", (username,))
    incoming_nudges = cur.fetchall()
    if incoming_nudges:
        st.divider()
        st.subheader("Messages")
        for sender, msg, ts in incoming_nudges:
            st.write(f"**{sender}** ({ts}): _{msg}_")


# ---------------------------------------------------------
# Tab 2: Log Run (Map Route, Strava Bulk Import, WOD, GPX, Photo)
# ---------------------------------------------------------
with tab_log:
    if "active_workout_preset" not in st.session_state:
        st.session_state["active_workout_preset"] = None
    if "active_wod_prefill" not in st.session_state:
        st.session_state["active_wod_prefill"] = None

    if team_wod_row:
        wod_title, wod_mi, wod_min, wod_surf, wod_rpe, wod_notes, wod_by, wod_ts = team_wod_row
        with st.container(border=True):
            wc1, wc2 = st.columns([3.5, 1.3])
            with wc1:
                st.markdown(f"**{user_team} Workout of the Day:** {wod_title}")
                st.caption(f"{wod_mi} mi • {wod_min} min • {wod_surf} • RPE {wod_rpe}/10 (Posted by {wod_by})")
                if wod_notes:
                    st.write(wod_notes)
            with wc2:
                st.write("")
                if st.button("Log Today's Workout", type="primary", use_container_width=True):
                    st.session_state["active_wod_prefill"] = {
                        "miles": float(wod_mi),
                        "minutes": float(wod_min),
                        "surface": wod_surf,
                        "rpe": int(wod_rpe),
                        "notes": f"{wod_title} — {wod_notes}".strip(" —"),
                    }
                    st.session_state["active_workout_preset"] = None
                    st.rerun()

    wod_data = st.session_state.get("active_wod_prefill")
    preset_data = WORKOUT_PRESETS.get(st.session_state["active_workout_preset"]) if st.session_state["active_workout_preset"] else None
    active_fill = wod_data or preset_data

    default_miles = active_fill["miles"] if active_fill else 3.0
    default_minutes = active_fill["minutes"] if active_fill else 24.0
    default_date = get_local_today()
    default_notes = active_fill["notes"] if active_fill else ""
    default_surface = active_fill["surface"] if active_fill else "Road"
    default_rpe = active_fill["rpe"] if active_fill else 5
    default_elev = 0.0
    gpx_coords = (None, None, None, None)
    default_route_coords_json = ""

    with st.expander("Map Where You Ran (Interactive Route Builder)", expanded=False):
        st.caption("Tap along the roads or trails where you ran, click **Copy Route**, and paste the route code below.")
        last_lat, last_lon = 33.042, -116.868
        for r_item in my_runs:
            if r_item[6] is not None and r_item[7] is not None:
                last_lat, last_lon = float(r_item[6]), float(r_item[7])
                break
        render_interactive_route_mapper(center_lat=last_lat, center_lon=last_lon)
        pasted_map_json = st.text_input(
            "Paste Map Route Code (auto-fills distance & saves map)",
            placeholder='{"miles": 4.25, "coords": [[33.04, -116.86], ...]}',
            key="pasted_map_route_code",
        )
        if pasted_map_json.strip():
            try:
                parsed_map = json.loads(pasted_map_json.strip())
                pts_list = parsed_map.get("coords", [])
                map_mi = float(parsed_map.get("miles", 0.0))
                if len(pts_list) >= 2 and map_mi > 0:
                    default_miles = map_mi
                    default_minutes = round(map_mi * 7.5, 1)
                    gpx_coords = (pts_list[0][0], pts_list[0][1], pts_list[-1][0], pts_list[-1][1])
                    default_route_coords_json = json.dumps(pts_list)
                    st.success(f"Map Route Loaded: {map_mi:.2f} mi ({len(pts_list)} waypoints)")
            except Exception:
                st.warning("Invalid route code—tap at least 2 points on the map and click Copy Route.")

    with st.expander("Import All Strava Data (.ZIP Archive or activities.csv)", expanded=False):
        st.caption(
            "Upload your full **Strava Export .ZIP** (from Strava → Settings → My Account → Download Your Archive) "
            "or your **activities.csv** file to import your entire running history at once."
        )
        strava_file = st.file_uploader("Upload Strava .ZIP or activities.csv", type=["zip", "csv"], key="strava_bulk_uploader")
        if strava_file is not None:
            if st.button("Import All Strava Runs", type="primary", use_container_width=True):
                with st.spinner("Parsing your Strava archive..."):
                    strava_runs = parse_strava_bulk_export(strava_file)
                if not strava_runs:
                    st.warning("No running activities found in that file.")
                else:
                    existing_sigs = {
                        (str(r[1])[:10], round(float(r[2]), 1), round(float(r[3]), 0))
                        for r in my_runs
                    }
                    imported_cnt = 0
                    skipped_cnt = 0
                    for sr in strava_runs:
                        sig = (sr["run_date"][:10], round(sr["miles"], 1), round(sr["minutes"], 0))
                        if sig in existing_sigs:
                            skipped_cnt += 1
                            continue
                        existing_sigs.add(sig)
                        cur.execute(
                            "INSERT INTO runs (username, run_date, miles, minutes, notes, shoe, start_lat, start_lon, end_lat, end_lon, route_coords, rpe, soreness, elev_gain_ft, surface, is_public) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)",
                            (
                                username,
                                sr["run_date"],
                                sr["miles"],
                                sr["minutes"],
                                sr["notes"],
                                sr["shoe"],
                                sr["start_lat"],
                                sr["start_lon"],
                                sr["end_lat"],
                                sr["end_lon"],
                                sr["route_coords"],
                                5,
                                "Normal",
                                sr["elev_gain_ft"],
                                "Road",
                            ),
                        )
                        imported_cnt += 1
                    conn.commit()
                    safe_sync(conn)
                    st.success(f"Imported {imported_cnt} Strava runs! ({skipped_cnt} duplicates skipped)")
                    st.rerun()

    with st.expander("Import Single GPS Watch File (.GPX) or Webhook", expanded=False):
        gpx_file = st.file_uploader("Upload .GPX file (Garmin, Apple Watch, Coros, Strava)", type=["gpx"], key="gpx_uploader")
        if gpx_file is not None:
            parsed = parse_gpx_file(gpx_file)
            if parsed:
                default_miles = parsed["miles"]
                default_minutes = parsed["minutes"] if parsed["minutes"] > 0 else 24.0
                default_date = parsed["date"]
                default_elev = parsed["elev_gain_ft"]
                default_notes = f"{parsed['title']}"
                gpx_coords = (parsed["start_lat"], parsed["start_lon"], parsed["end_lat"], parsed["end_lon"])
                default_route_coords_json = json.dumps(parsed["route_coords"])

                st.success(f"Loaded {parsed['miles']} mi in {parsed['minutes']} min ({parsed['date']})")
                if parsed["elev_gain_ft"] > 0 and parsed["gap_pace"]:
                    st.info(f"Elevation: +{int(parsed['elev_gain_ft'])} ft • Flat-Equivalent Pace: {parsed['gap_pace']}/mi")

                course_msg = find_matched_course_comparison(
                    my_runs,
                    parsed["miles"],
                    default_minutes,
                    parsed["start_lat"],
                    parsed["start_lon"],
                    parsed["end_lat"],
                    parsed["end_lon"],
                )
                if course_msg:
                    st.info(course_msg)

                if not parsed["splits_df"].empty:
                    st.dataframe(parsed["splits_df"], use_container_width=True, hide_index=True)
                if not parsed["map_df"].empty:
                    st.map(parsed["map_df"], zoom=13)
            else:
                st.error("Could not read GPS points from file.")

        watch_token = make_watch_token(username)
        webhook_url = f"{SITE_URL}/webhook/watch?user={username}&token={watch_token}"
        st.caption("Personal Watch Webhook URL:")
        st.code(webhook_url, language="text")

    st.subheader("Log Workout")
    st.caption("Quick-fill a workout preset:")
    p_cols = st.columns(len(WORKOUT_PRESETS))
    for idx, p_name in enumerate(WORKOUT_PRESETS.keys()):
        with p_cols[idx]:
            if st.button(p_name, key=f"preset_btn_{p_name}", use_container_width=True):
                st.session_state["active_workout_preset"] = p_name
                st.session_state["active_wod_prefill"] = None
                st.rerun()

    surface_choices = ["Road", "Dirt / Trail", "Track", "Grass / XC", "Treadmill"]
    default_surf_idx = surface_choices.index(default_surface) if default_surface in surface_choices else 0
    shoe_options = ["None"] + [s[1] for s in my_shoes]

    with st.form("log_run_form"):
        c_d, c_m1, c_m2 = st.columns(3)
        with c_d:
            run_date = st.date_input("Date", value=default_date)
        with c_m1:
            miles = st.number_input("Miles", min_value=0.1, max_value=100.0, value=float(default_miles), step=0.01)
        with c_m2:
            minutes = st.number_input("Minutes", min_value=1.0, max_value=1000.0, value=float(default_minutes), step=0.1)

        surf_col, shoe_col, feel_col = st.columns(3)
        with surf_col:
            surface_val = st.selectbox("Surface", surface_choices, index=default_surf_idx)
        with shoe_col:
            selected_shoe = st.selectbox("Shoes", shoe_options)
        with feel_col:
            soreness_val = st.selectbox("How did it feel?", ["Fresh", "Normal", "Tight", "Sore"])

        rpe_val = st.slider("Effort (1 = Easy, 10 = All Out)", min_value=1, max_value=10, value=int(default_rpe))
        post_photo = st.file_uploader("Photo (optional)", type=["jpg", "jpeg", "png", "webp"], key="run_post_photo")
        notes = st.text_input("Notes (optional)", value=default_notes, placeholder="Easy morning miles, splits, or thoughts...")
        share_to_feed = st.checkbox("Post to public feed", value=True)

        if st.form_submit_button("Save Run", type="primary", use_container_width=True):
            shoe_val = "" if selected_shoe == "None" else selected_shoe
            photo_encoded = ""
            if post_photo is not None:
                raw_bytes = post_photo.read()
                if HAS_PIL:
                    img_obj = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
                    img_obj.thumbnail((960, 960))
                    out_buf = io.BytesIO()
                    img_obj.save(out_buf, format="JPEG", quality=80)
                    raw_bytes = out_buf.getvalue()
                photo_encoded = base64.b64encode(raw_bytes).decode("utf-8")

            pr_banner = check_and_record_automatic_pr(conn, cur, username, float(miles), float(minutes), str(run_date), my_all_prs)
            final_notes = f"[{pr_banner}] {notes.strip()}".strip() if pr_banner else notes.strip()

            cur.execute(
                "INSERT INTO runs (username, run_date, miles, minutes, notes, shoe, start_lat, start_lon, end_lat, end_lon, route_coords, rpe, soreness, elev_gain_ft, surface, photo_b64, is_public) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    username,
                    str(run_date),
                    float(miles),
                    float(minutes),
                    final_notes,
                    shoe_val,
                    gpx_coords[0],
                    gpx_coords[1],
                    gpx_coords[2],
                    gpx_coords[3],
                    default_route_coords_json,
                    int(rpe_val),
                    soreness_val,
                    float(default_elev),
                    surface_val,
                    photo_encoded,
                    1 if share_to_feed else 0,
                ),
            )
            conn.commit()
            safe_sync(conn)
            st.session_state["active_workout_preset"] = None
            st.session_state["active_wod_prefill"] = None
            if pr_banner:
                st.balloons()
                st.success(f"Saved {miles} mi — {pr_banner}")
            else:
                st.success(f"Saved {miles} mi!")
            st.rerun()

    if my_runs:
        with st.expander("Training Log History & CSV Export", expanded=False):
            df_runs = pd.DataFrame(
                my_runs,
                columns=["ID", "Date", "Miles", "Minutes", "Notes", "Shoe", "s_lat", "s_lon", "e_lat", "e_lon", "RPE", "Feel", "Elev (ft)", "Surface", "route_coords"],
            )
            df_runs["Surface"] = df_runs["Surface"].fillna("Road")
            df_runs["Pace"] = df_runs.apply(lambda r: f"{format_seconds_to_pace((r['Minutes'] * 60.0) / max(r['Miles'], 0.01))}/mi", axis=1)

            st.bar_chart(df_runs.groupby("Date")["Miles"].sum())
            export_df = df_runs[["Date", "Miles", "Minutes", "Pace", "Surface", "RPE", "Feel", "Shoe", "Notes"]]
            st.dataframe(export_df, use_container_width=True, hide_index=True)

            st.download_button(
                label="Download CSV",
                data=export_df.to_csv(index=False).encode("utf-8"),
                file_name=f"running_rivals_{username}.csv",
                mime="text/csv",
            )

            del_choices = {f"#{r[0]} — {r[1]} | {r[2]} mi ({r[4] or 'Run'})": r[0] for r in my_runs}
            chosen_del = st.selectbox("Delete a run", list(del_choices.keys()))
            if st.button("Delete Selected Run"):
                cur.execute("DELETE FROM runs WHERE id = ? AND username = ?", (del_choices[chosen_del], username))
                cur.execute("DELETE FROM kudos WHERE run_id = ?", (del_choices[chosen_del],))
                cur.execute("DELETE FROM comments WHERE run_id = ?", (del_choices[chosen_del],))
                conn.commit()
                safe_sync(conn)
                st.success("Deleted.")
                st.rerun()


# ---------------------------------------------------------
# Tab 3: Activity Feed (Follows, Maps, Comments) & Team Chat
# ---------------------------------------------------------
with tab_feed:
    feed_view = st.radio("View", ["Activity Feed", "Find & Follow Runners", "Team Chat"], horizontal=True)

    if feed_view == "Find & Follow Runners":
        st.subheader("Runners Directory & Mutual Follows")
        f_search = st.text_input("Search by username or school", placeholder="Type a name or school...", key="follow_dir_search")
        cur.execute(
            "SELECT username, team, pr_1600, pr_5k FROM users WHERE username != ? AND COALESCE(is_ai_rival, 0) = 0 ORDER BY username ASC",
            (username,),
        )
        all_athletes = cur.fetchall()
        shown_athletes = [
            a for a in all_athletes
            if not f_search.strip()
            or f_search.strip().lower() in a[0].lower()
            or f_search.strip().lower() in (a[1] or "").lower()
        ]
        for ath_u, ath_team, ath_16, ath_5k in shown_athletes[:30]:
            is_following = ath_u in following_set
            follows_me = ath_u in followers_set
            rel_badge = "Mutual" if (is_following and follows_me) else ("Follows you" if follows_me else "")
            with st.container(border=True):
                ac1, ac2 = st.columns([3.5, 1.3])
                with ac1:
                    st.markdown(f"**{ath_u}** {f'({ath_team})' if ath_team else ''} {f'`{rel_badge}`' if rel_badge else ''}")
                    prs_summary = " • ".join([x for x in [f"1600m: {ath_16}" if ath_16 else "", f"5K: {ath_5k}" if ath_5k else ""] if x])
                    st.caption(prs_summary or "Running Rivals Athlete")
                with ac2:
                    if is_following:
                        if st.button("Following ✓", key=f"unfollow_dir_{ath_u}", use_container_width=True):
                            cur.execute("DELETE FROM follows WHERE follower = ? AND following = ?", (username, ath_u))
                            conn.commit()
                            safe_sync(conn)
                            st.rerun()
                    else:
                        btn_lbl = "Follow Back" if follows_me else "Follow"
                        if st.button(btn_lbl, type="primary", key=f"follow_dir_{ath_u}", use_container_width=True):
                            cur.execute(
                                "INSERT OR IGNORE INTO follows (follower, following, created_at) VALUES (?, ?, ?)",
                                (username, ath_u, get_local_now().strftime("%Y-%m-%d")),
                            )
                            conn.commit()
                            safe_sync(conn)
                            st.rerun()

    elif feed_view == "Team Chat":
        if not user_team:
            st.info("Set your **Team or School** in the **PRs & Gear** tab to unlock your team's conversation thread and Workout of the Day.")
        else:
            st.subheader(f"{user_team} Team Hub")
            with st.expander("Post or Update Team Workout of the Day (WOD)", expanded=False):
                with st.form("team_wod_form"):
                    w_title = st.text_input("Workout Title", value=team_wod_row[0] if team_wod_row else "6×800m Interval Session")
                    wc_1, wc_2, wc_3, wc_4 = st.columns(4)
                    with wc_1:
                        w_mi = st.number_input("Miles", 0.5, 30.0, float(team_wod_row[1]) if team_wod_row else 6.0, 0.5)
                    with wc_2:
                        w_min = st.number_input("Minutes", 5.0, 300.0, float(team_wod_row[2]) if team_wod_row else 42.0, 1.0)
                    with wc_3:
                        w_surf = st.selectbox("Surface", ["Track", "Road", "Dirt / Trail", "Grass / XC"], index=0)
                    with wc_4:
                        w_rpe = st.number_input("Effort (1-10)", 1, 10, int(team_wod_row[4]) if team_wod_row else 8, 1)
                    w_notes = st.text_input("Splits / Details", value=team_wod_row[5] if team_wod_row else "2 mi warm-up + 6×800m @ 5K pace (90s rest) + 1 mi cool-down")
                    if st.form_submit_button("Pin Workout of the Day", type="primary"):
                        cur.execute(
                            "INSERT INTO team_wod (team, title, miles, minutes, surface, rpe, notes, posted_by, updated_at) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                            "ON CONFLICT(team) DO UPDATE SET title=excluded.title, miles=excluded.miles, minutes=excluded.minutes, "
                            "surface=excluded.surface, rpe=excluded.rpe, notes=excluded.notes, posted_by=excluded.posted_by, updated_at=excluded.updated_at",
                            (user_team, w_title.strip(), float(w_mi), float(w_min), w_surf, int(w_rpe), w_notes.strip(), username, get_local_now().strftime("%b %d")),
                        )
                        conn.commit()
                        safe_sync(conn)
                        st.success("Pinned Workout of the Day!")
                        st.rerun()

            if team_wod_row:
                wod_title, wod_mi, wod_min, wod_surf, wod_rpe, wod_notes, wod_by, wod_ts = team_wod_row
                st.info(f"**Pinned WOD ({wod_ts} by {wod_by}):** **{wod_title}** — {wod_mi} mi / {wod_min} min ({wod_surf}, RPE {wod_rpe}/10). _{wod_notes}_")

            with st.form("team_chat_form", clear_on_submit=True):
                tc1, tc2 = st.columns([4.2, 1])
                with tc1:
                    team_msg = st.text_input(
                        "Message",
                        placeholder=f"Message {user_team} (practice time, splits, meet rides...)",
                        label_visibility="collapsed",
                    )
                with tc2:
                    send_team_btn = st.form_submit_button("Post", type="primary", use_container_width=True)

                if send_team_btn and team_msg.strip():
                    cur.execute(
                        "INSERT INTO team_chat (team, author, body, created_at) VALUES (?, ?, ?, ?)",
                        (user_team, username, team_msg.strip(), get_local_now().strftime("%b %d, %I:%M %p")),
                    )
                    conn.commit()
                    safe_sync(conn)
                    st.rerun()

            cur.execute(
                "SELECT id, author, body, created_at FROM team_chat WHERE team = ? ORDER BY id DESC LIMIT 40",
                (user_team,),
            )
            chat_rows = cur.fetchall()
            if chat_rows:
                for msg_id, c_author, c_body, c_ts in chat_rows:
                    with st.container(border=True):
                        st.markdown(f"**{c_author}** • `{c_ts}`")
                        st.write(c_body)
            else:
                st.caption(f"No messages in {user_team} yet. Start the conversation above!")

    else:
        feed_scope = st.radio("Show", ["All Runners", "Following", "My Team"], horizontal=True, key="feed_scope_radio")

        if feed_scope == "My Team" and user_team:
            cur.execute("""
                SELECT r.id, r.username, u.team, r.run_date, r.miles, r.minutes, r.notes, r.rpe, r.surface, COALESCE(r.photo_b64, ''), COALESCE(r.route_coords, '')
                FROM runs r
                JOIN users u ON r.username = u.username
                WHERE u.team = ? AND COALESCE(r.is_public, 1) = 1
                ORDER BY r.run_date DESC, r.id DESC
                LIMIT 25
            """, (user_team,))
        elif feed_scope == "Following":
            target_authors = list(following_set | {username})
            placeholders = ",".join("?" for _ in target_authors)
            cur.execute(f"""
                SELECT r.id, r.username, u.team, r.run_date, r.miles, r.minutes, r.notes, r.rpe, r.surface, COALESCE(r.photo_b64, ''), COALESCE(r.route_coords, '')
                FROM runs r
                JOIN users u ON r.username = u.username
                WHERE r.username IN ({placeholders}) AND COALESCE(r.is_public, 1) = 1
                ORDER BY r.run_date DESC, r.id DESC
                LIMIT 25
            """, tuple(target_authors))
        else:
            cur.execute("""
                SELECT r.id, r.username, u.team, r.run_date, r.miles, r.minutes, r.notes, r.rpe, r.surface, COALESCE(r.photo_b64, ''), COALESCE(r.route_coords, '')
                FROM runs r
                JOIN users u ON r.username = u.username
                WHERE COALESCE(r.is_public, 1) = 1
                ORDER BY r.run_date DESC, r.id DESC
                LIMIT 25
            """)
        recent_feed = cur.fetchall()

        if recent_feed:
            for r_id, r_user, r_team, r_dt, r_mi, r_min, r_note, r_rpe, r_surf, r_photo, r_route_json in recent_feed:
                cur.execute("SELECT COUNT(*) FROM kudos WHERE run_id = ?", (r_id,))
                k_count = cur.fetchone()[0]
                cur.execute(
                    "SELECT author, body, created_at FROM comments WHERE run_id = ? ORDER BY id ASC",
                    (r_id,),
                )
                run_comments = cur.fetchall()
                pace_str = format_seconds_to_pace((float(r_min) * 60.0) / max(float(r_mi), 0.01))

                with st.container(border=True):
                    fc1, fc2, fc3 = st.columns([3.4, 1.1, 1.1])
                    with fc1:
                        crew_tag = f" ({r_team})" if r_team else ""
                        st.markdown(f"**{r_user}**{crew_tag} • `{r_dt}`")
                        st.caption(f"{r_mi} mi in {r_min} min ({pace_str}/mi) • {r_surf or 'Road'} • RPE {r_rpe or 5}/10")
                    with fc2:
                        if r_user != username:
                            if r_user in following_set:
                                if st.button("Following", key=f"f_unfol_{r_id}_{r_user}", use_container_width=True):
                                    cur.execute("DELETE FROM follows WHERE follower = ? AND following = ?", (username, r_user))
                                    conn.commit()
                                    safe_sync(conn)
                                    st.rerun()
                            else:
                                f_lbl = "Follow Back" if r_user in followers_set else "Follow"
                                if st.button(f_lbl, key=f"f_fol_{r_id}_{r_user}", use_container_width=True):
                                    cur.execute(
                                        "INSERT OR IGNORE INTO follows (follower, following, created_at) VALUES (?, ?, ?)",
                                        (username, r_user, get_local_now().strftime("%Y-%m-%d")),
                                    )
                                    conn.commit()
                                    safe_sync(conn)
                                    st.rerun()
                    with fc3:
                        if st.button(f"Kudos ({k_count})", key=f"kudos_{r_id}", use_container_width=True):
                            try:
                                cur.execute("INSERT INTO kudos (run_id, giver) VALUES (?, ?)", (r_id, username))
                                conn.commit()
                                safe_sync(conn)
                                st.rerun()
                            except Exception:
                                st.toast("Already gave kudos.")

                    if r_note:
                        st.write(r_note)
                    if r_route_json:
                        try:
                            pts_arr = json.loads(r_route_json)
                            if len(pts_arr) >= 2:
                                st.map(pd.DataFrame(pts_arr, columns=["lat", "lon"]), zoom=13)
                        except Exception:
                            pass
                    if r_photo:
                        st.image(base64.b64decode(r_photo), use_container_width=True)

                    with st.expander(f"Comments ({len(run_comments)})", expanded=len(run_comments) > 0):
                        for cm_author, cm_body, cm_ts in run_comments:
                            st.markdown(f"**{cm_author}** `{cm_ts}`: {cm_body}")
                        with st.form(f"comment_form_{r_id}", clear_on_submit=True):
                            cc_in, cc_btn = st.columns([4.2, 1])
                            with cc_in:
                                new_cm = st.text_input(
                                    "Reply",
                                    placeholder="Add a comment...",
                                    label_visibility="collapsed",
                                    key=f"cm_input_{r_id}",
                                )
                            with cc_btn:
                                post_cm = st.form_submit_button("Reply", use_container_width=True)
                            if post_cm and new_cm.strip():
                                cur.execute(
                                    "INSERT INTO comments (run_id, author, body, created_at) VALUES (?, ?, ?, ?)",
                                    (r_id, username, new_cm.strip(), get_local_now().strftime("%b %d %I:%M%p")),
                                )
                                conn.commit()
                                safe_sync(conn)
                                st.rerun()
        else:
            st.info("No runs posted yet.")


# ---------------------------------------------------------
# Tab 4: Standings, Team Invite Link, Relays & XC Meet
# ---------------------------------------------------------
with tab_board:
    if user_team:
        share_url = f"{SITE_URL}/?crew={user_team.replace(' ', '%20')}"
        st.markdown(f"**{user_team} Invite Link:**")
        st.code(share_url, language="text")

        cur.execute("SELECT goal_title, target_miles FROM crew_goals WHERE team = ?", (user_team,))
        cg = cur.fetchone()
        cg_title = cg[0] if cg else "1,000-Mile Team Goal"
        cg_target = float(cg[1]) if cg else 1000.0

        cur.execute("""
            SELECT COALESCE(SUM(r.miles), 0)
            FROM runs r
            JOIN users u ON r.username = u.username
            WHERE u.team = ?
        """, (user_team,))
        crew_total_miles = round(float(cur.fetchone()[0]), 1)
        cg_pct = min(crew_total_miles / max(cg_target, 1.0), 1.0)
        st.write(f"**{cg_title}:** `{crew_total_miles} / {cg_target:.0f} mi` ({int(cg_pct * 100)}%)")
        st.progress(cg_pct)

        with st.expander("Edit Team Goal", expanded=False):
            with st.form("crew_goal_form"):
                new_cg_title = st.text_input("Goal Name", value=cg_title)
                new_cg_target = st.number_input("Target Miles", min_value=50.0, max_value=50000.0, value=cg_target, step=50.0)
                if st.form_submit_button("Save"):
                    cur.execute(
                        "INSERT INTO crew_goals (team, goal_title, target_miles) VALUES (?, ?, ?) "
                        "ON CONFLICT(team) DO UPDATE SET goal_title = excluded.goal_title, target_miles = excluded.target_miles",
                        (user_team, new_cg_title.strip(), float(new_cg_target)),
                    )
                    conn.commit()
                    safe_sync(conn)
                    st.success("Updated!")
                    st.rerun()

    st.subheader("Leaderboard")
    crew_filter = st.radio("Filter", ["All Runners", "Following", "My Team"], horizontal=True)

    if crew_filter == "My Team" and user_team:
        cur.execute("SELECT username, team FROM users WHERE team = ?", (user_team,))
    elif crew_filter == "Following":
        target_f = list(following_set | {username})
        placeholders = ",".join("?" for _ in target_f)
        cur.execute(f"SELECT username, team FROM users WHERE username IN ({placeholders})", tuple(target_f))
    else:
        cur.execute("SELECT username, team FROM users WHERE COALESCE(is_ai_rival, 0) = 0")
    all_users = cur.fetchall()

    board_rows = []
    for u_name, u_tm in all_users:
        cur.execute("SELECT run_date, miles FROM runs WHERE username = ?", (u_name,))
        u_runs = cur.fetchall()
        u_miles = round(sum(float(x[1]) for x in u_runs), 1)
        u_wk_miles = round(sum(float(x[1]) for x in u_runs if parse_run_date_safe(x[0]) >= week_start), 1)
        u_streak = calculate_streak([x[0] for x in u_runs])
        board_rows.append({
            "Athlete": u_name,
            "Team": u_tm or "Open",
            "Week": u_wk_miles,
            "Streak": f"{u_streak}d",
            "Total": u_miles,
        })

    if board_rows:
        df_board = pd.DataFrame(board_rows).sort_values(by=["Total"], ascending=False)
        st.dataframe(df_board, use_container_width=True, hide_index=True)

    with st.expander("XC Dual Meet Simulator (Top 5 5K Scorers)", expanded=False):
        cur.execute("SELECT DISTINCT team FROM users WHERE team != ''")
        teams_list = [t[0] for t in cur.fetchall()]
        if len(teams_list) >= 2:
            t1 = st.selectbox("Team A", teams_list, index=0)
            t2 = st.selectbox("Team B", teams_list, index=1)

            def get_crew_5k_runners(tm_name):
                cur.execute("SELECT username, pr_5k FROM users WHERE team = ?", (tm_name,))
                valid = []
                for rn, p5 in cur.fetchall():
                    sec = parse_time_to_seconds(p5)
                    if sec and sec > 600:
                        valid.append((rn, tm_name, sec, p5))
                return sorted(valid, key=lambda x: x[2])[:5]

            r_t1 = get_crew_5k_runners(t1)
            r_t2 = get_crew_5k_runners(t2)
            if r_t1 and r_t2:
                combined = sorted(r_t1 + r_t2, key=lambda x: x[2])
                score_1, score_2 = 0, 0
                meet_rows = []
                for place, (rn, tm, sec, p5_str) in enumerate(combined, start=1):
                    if tm == t1:
                        score_1 += place
                    else:
                        score_2 += place
                    meet_rows.append({"Place": f"#{place}", "Athlete": rn, "Team": tm, "5K PR": p5_str})
                s1_col, s2_col = st.columns(2)
                s1_col.metric(t1, f"{score_1} pts")
                s2_col.metric(t2, f"{score_2} pts")
                st.dataframe(pd.DataFrame(meet_rows), use_container_width=True, hide_index=True)
            else:
                st.info("Both teams need saved 5K PRs in PRs & Gear.")
        else:
            st.info("Needs at least two teams with saved 5K PRs.")

    with st.expander("Track Relay Order Optimizer (4×100, 4×400, 4×800)", expanded=False):
        relay_ev = st.radio("Event", ["4×100m", "4×400m", "4×800m"], horizontal=True)
        rc1, rc2, rc3, rc4 = st.columns(4)
        default_splits = ["11.40", "11.55", "11.65", "11.30"] if "100" in relay_ev else (["52.5", "53.4", "54.0", "51.8"] if "400" in relay_ev else ["2:02.0", "2:05.5", "2:06.0", "2:00.5"])
        leg_inputs = []
        for idx, col_obj in enumerate([rc1, rc2, rc3, rc4], start=1):
            with col_obj:
                r_nm = st.text_input(f"Runner {idx}", value=f"Runner {idx}", key=f"rel_nm_{idx}")
                r_sp = st.text_input(f"Split {idx}", value=default_splits[idx - 1], key=f"rel_sp_{idx}")
                s_val = parse_time_to_seconds(r_sp)
                if s_val:
                    leg_inputs.append((r_nm, s_val, r_sp))

        if len(leg_inputs) == 4:
            sorted_legs = sorted(leg_inputs, key=lambda x: x[1])
            optimal_order = [sorted_legs[1], sorted_legs[2], sorted_legs[3], sorted_legs[0]]
            total_relay_sec = sum(x[1] for x in optimal_order)
            st.success(
                f"**Projected {relay_ev}: `{format_seconds_to_pace(total_relay_sec, True)}`** • "
                f"Order: 1. {optimal_order[0][0]} → 2. {optimal_order[1][0]} → 3. {optimal_order[2][0]} → Anchor: **{optimal_order[3][0]}**"
            )


# ---------------------------------------------------------
# Tab 5: Course & Event Converter
# ---------------------------------------------------------
with tab_converter:
    conv_course_anet, conv_event_tab = st.tabs(["XC Course Converter", "Event-to-Event Equalizer"])

    with conv_course_anet:
        preset_names = list(BUILTIN_COURSES.keys())
        p_col1, p_col2 = st.columns(2)
        with p_col1:
            quick_a = st.selectbox("Course A", ["Custom Course"] + preset_names, index=1)
            race_a_input = st.text_input(
                "Course A Name",
                value="Woodbridge Cross Country Classic (SilverLakes 3.0 mi)" if quick_a == "Custom Course" else quick_a,
            )
        with p_col2:
            quick_b = st.selectbox("Course B", ["Custom Course"] + preset_names, index=2)
            race_b_input = st.text_input(
                "Course B Name",
                value="Mt. SAC Cross Country Course (2.93 / 3.0 mi)" if quick_b == "Custom Course" else quick_b,
            )

        t_col1, t_col2 = st.columns(2)
        with t_col1:
            your_time_a_str = st.text_input("Your Time at Course A", value="15:30")
        with t_col2:
            rival_time_b_str = st.text_input("Rival Time at Course B (optional)", value="16:35")

        if st.button("Convert Time", type="primary", use_container_width=True):
            in_sec_a = parse_time_to_seconds(your_time_a_str)
            if not in_sec_a:
                st.error("Enter a valid time (e.g., 15:30).")
            else:
                with st.spinner("Converting..."):
                    conv_res = convert_athletic_net_courses(race_a_input.strip(), race_b_input.strip(), your_time_a_str.strip(), in_sec_a)
                st.session_state["last_course_conv"] = (conv_res, your_time_a_str.strip(), rival_time_b_str.strip())

        if "last_course_conv" in st.session_state:
            conv_res, saved_time_a, saved_rival_b = st.session_state["last_course_conv"]
            conv_sec = conv_res["converted_sec"]
            in_sec = parse_time_to_seconds(saved_time_a) or conv_sec
            diff_sec = round(conv_sec - in_sec, 1)

            st.success(f"**Equivalent Time at {conv_res['race_b_resolved']}: `{format_seconds_to_pace(conv_sec, True)}`** (`{diff_sec:+.1f}s`)")

            riv_sec_b = parse_time_to_seconds(saved_rival_b)
            if riv_sec_b:
                diff_b = round(riv_sec_b - conv_sec, 1)
                if diff_b > 0:
                    st.info(f"You beat your rival's `{saved_rival_b}` by **{diff_b}s** after course adjustment.")
                elif diff_b < 0:
                    st.warning(f"Behind your rival's `{saved_rival_b}` by **{abs(diff_b)}s** after course adjustment.")

            if conv_res["sample_comparisons"]:
                st.dataframe(pd.DataFrame(conv_res["sample_comparisons"]), use_container_width=True, hide_index=True)

    with conv_event_tab:
        ec1, ec2 = st.columns(2)
        with ec1:
            st.markdown(f"**{username}**")
            ev_a = st.selectbox("Event A", STANDARD_EVENTS, index=5, key="ev_a")
            custom_m_a = st.number_input("Meters A", 50.0, 100000.0, 3000.0, 100.0, key="cm_a") if ev_a == "Custom" else 3000.0
            time_a_str = st.text_input("Mark A", value=my_all_prs.get(ev_a) or DEFAULT_EVENT_MARKS.get(ev_a, "4:55"), key="t_a")

        with ec2:
            rival_label_box = active_rival if active_rival else "Rival"
            st.markdown(f"**{rival_label_box}**")
            ev_b = st.selectbox("Event B", STANDARD_EVENTS, index=0, key="ev_b")
            custom_m_b = st.number_input("Meters B", 50.0, 100000.0, 3000.0, 100.0, key="cm_b") if ev_b == "Custom" else 3000.0
            time_b_str = st.text_input("Mark B", value=DEFAULT_EVENT_MARKS.get(ev_b, "11.80"), key="t_b")

        sec_a = parse_time_to_seconds(time_a_str)
        sec_b = parse_time_to_seconds(time_b_str)

        if sec_a and sec_b:
            pts_a = compute_cross_event_points(ev_a, sec_a, custom_m_a)
            pts_b = compute_cross_event_points(ev_b, sec_b, custom_m_b)
            equiv_a_in_b = convert_points_to_event_seconds(pts_a, ev_b, custom_m_b)
            equiv_b_in_a = convert_points_to_event_seconds(pts_b, ev_a, custom_m_a)

            m_a, m_b = st.columns(2)
            m_a.metric(f"{username} ({ev_a})", f"{pts_a} pts", delta=f"= {format_seconds_to_pace(equiv_a_in_b, True)} in {ev_b}")
            m_b.metric(f"{rival_label_box} ({ev_b})", f"{pts_b} pts", delta=f"= {format_seconds_to_pace(equiv_b_in_a, True)} in {ev_a}")


# ---------------------------------------------------------
# Tab 6: Profile, AI Auto-Fill My PRs, Editable PRs, Progression & Shoes
# ---------------------------------------------------------
with tab_gear:
    st.subheader("Profile & Personal Records")

    with st.container(border=True):
        st.caption("Let AI look up your verified Athletic.net marks to pre-fill your PRs—you can edit any box below before saving.")
        ai_c1, ai_c2, ai_c3 = st.columns([2.1, 1.7, 1.5])
        with ai_c1:
            ai_lookup_name = st.text_input("Your Athletic.net Full Name", value=username, key="ai_self_name")
        with ai_c2:
            ai_lookup_school = st.text_input("School / Team", value=user_team, placeholder="e.g., Ramona", key="ai_self_school")
        with ai_c3:
            st.write("")
            st.write("")
            if st.button("AI Auto-Fill My PRs", use_container_width=True):
                with st.spinner("Searching Athletic.net for your PRs..."):
                    fetched_me = fetch_full_athlete_prs(ai_lookup_name, ai_lookup_school)
                if fetched_me.get("found"):
                    st.session_state["ai_prefilled_prs"] = fetched_me["prs"]
                    if fetched_me.get("school") and not user_team:
                        st.session_state["ai_prefilled_school"] = fetched_me["school"]
                    st.success(f"Found {len(fetched_me['prs'])} PRs! Review or edit any field below and click Save Profile & PRs.")
                else:
                    st.warning("No Athletic.net marks found for that name—enter your PRs manually below.")

    ai_prs = st.session_state.get("ai_prefilled_prs", {})
    default_team_val = st.session_state.get("ai_prefilled_school", user_team)

    default_race_dt = get_local_today() + timedelta(days=21)
    if goal_race_date:
        try:
            default_race_dt = parse_run_date_safe(goal_race_date)
        except Exception:
            pass

    with st.form("pr_form"):
        c_t1, c_t2 = st.columns(2)
        with c_t1:
            t_in = st.text_input("Team or School", value=default_team_val)
            gr_name = st.text_input("Goal Race (optional)", value=goal_race_name, placeholder="e.g., League Finals")
        with c_t2:
            wg_in = st.number_input("Weekly Mileage Goal", min_value=1.0, max_value=200.0, value=weekly_goal, step=1.0)
            gr_date = st.date_input("Goal Race Date", value=default_race_dt)

        c_pr1, c_pr2 = st.columns(2)
        with c_pr1:
            p100 = st.text_input("100m", value=ai_prs.get("100m") or pr_100)
            p200 = st.text_input("200m", value=ai_prs.get("200m") or pr_200)
            p400 = st.text_input("400m", value=ai_prs.get("400m") or pr_400)
            p800 = st.text_input("800m", value=ai_prs.get("800m") or pr_800)
            p1200 = st.text_input("1200m", value=ai_prs.get("1200m") or pr_1200)
        with c_pr2:
            p16 = st.text_input("1600m", value=ai_prs.get("1600m") or pr_1600)
            p3mi = st.text_input("3 Mile", value=ai_prs.get("3 Mile") or pr_3mi)
            p5k = st.text_input("5K", value=ai_prs.get("5K") or pr_5k)
            phalf = st.text_input("Half Marathon", value=ai_prs.get("Half Marathon") or pr_half)
            pmar = st.text_input("Marathon", value=ai_prs.get("Marathon") or pr_marathon)

        cc1, cc2 = st.columns(2)
        with cc1:
            pcust_ev = st.text_input("Custom Event", value=pr_custom_event, placeholder="e.g., 3200m")
        with cc2:
            pcust_tm = st.text_input("Custom PR", value=pr_custom_time, placeholder="e.g., 10:05")

        if st.form_submit_button("Save Profile & PRs", type="primary", use_container_width=True):
            updated_map = {
                "100m": p100.strip(),
                "200m": p200.strip(),
                "400m": p400.strip(),
                "800m": p800.strip(),
                "1200m": p1200.strip(),
                "1600m": p16.strip(),
                "3 Mile": p3mi.strip(),
                "5K": p5k.strip(),
                "Half Marathon": phalf.strip(),
                "Marathon": pmar.strip(),
            }
            for ev_k, new_m in updated_map.items():
                if new_m and new_m != my_all_prs.get(ev_k, ""):
                    sec_v = parse_time_to_seconds(new_m)
                    if sec_v:
                        cur.execute(
                            "INSERT INTO pr_history (username, event_name, mark_str, seconds, recorded_date) VALUES (?, ?, ?, ?, ?)",
                            (username, ev_k, new_m, float(sec_v), str(today_dt)),
                        )

            cur.execute(
                "UPDATE users SET team = ?, weekly_goal = ?, goal_race_name = ?, goal_race_date = ?, "
                "pr_100 = ?, pr_200 = ?, pr_400 = ?, pr_800 = ?, pr_1200 = ?, "
                "pr_1600 = ?, pr_3mi = ?, pr_5k = ?, pr_half = ?, pr_marathon = ?, "
                "pr_custom_event = ?, pr_custom_time = ?, pr_locked = 1 WHERE username = ?",
                (
                    t_in.strip(),
                    float(wg_in),
                    gr_name.strip(),
                    str(gr_date),
                    p100.strip(),
                    p200.strip(),
                    p400.strip(),
                    p800.strip(),
                    p1200.strip(),
                    p16.strip(),
                    p3mi.strip(),
                    p5k.strip(),
                    phalf.strip(),
                    pmar.strip(),
                    pcust_ev.strip(),
                    pcust_tm.strip(),
                    username,
                ),
            )
            conn.commit()
            safe_sync(conn)
            st.session_state.pop("ai_prefilled_prs", None)
            st.session_state.pop("ai_prefilled_school", None)
            st.success("Profile & PRs saved!")
            st.rerun()

    cur.execute(
        "SELECT event_name, mark_str, seconds, recorded_date FROM pr_history WHERE username = ? ORDER BY recorded_date ASC, id ASC",
        (username,),
    )
    pr_hist_rows = cur.fetchall()
    if pr_hist_rows:
        with st.expander("PR Progression History & Chart", expanded=False):
            df_pr_hist = pd.DataFrame(pr_hist_rows, columns=["Event", "Mark", "Seconds", "Date"])
            ev_choices = sorted(df_pr_hist["Event"].unique().tolist())
            sel_prog_ev = st.selectbox("Select Event", ev_choices, key="pr_prog_ev_sel")
            sub_pr = df_pr_hist[df_pr_hist["Event"] == sel_prog_ev]
            st.line_chart(sub_pr.set_index("Date")["Seconds"])
            st.dataframe(sub_pr[["Date", "Event", "Mark"]], use_container_width=True, hide_index=True)

    with st.expander("NCAA Recruiting Standards (D1 / D2 / D3 / NAIA)", expanded=False):
        rec_gender = st.radio("Division", ["Boys / Men", "Girls / Women"], horizontal=True)
        rec_rows = []
        for ev_k, stds in RECRUITING_STANDARDS[rec_gender].items():
            u_mark = my_all_prs.get(ev_k, "")
            u_sec = parse_time_to_seconds(u_mark)
            if not u_sec:
                status = "Add PR above"
            elif u_sec <= stds["NCAA D1 Scholarship"]:
                status = "D1 Scholarship"
            elif u_sec <= stds["NCAA D1 Walk-On / D2"]:
                status = "D1 Walk-On / D2"
            elif u_sec <= stds["NCAA D3 / NAIA"]:
                status = "D3 / NAIA"
            else:
                gap_d3 = round(u_sec - stds["NCAA D3 / NAIA"], 1)
                status = f"+{gap_d3}s to D3/NAIA"
            rec_rows.append({
                "Event": ev_k,
                "Your PR": u_mark or "—",
                "D1 Walk-On": format_seconds_to_pace(stds["NCAA D1 Walk-On / D2"], True),
                "D3 / NAIA": format_seconds_to_pace(stds["NCAA D3 / NAIA"], True),
                "Status": status,
            })
        st.dataframe(pd.DataFrame(rec_rows), use_container_width=True, hide_index=True)

    with st.expander("Shoe Mileage Tracker (400-Mile Rotation)", expanded=False):
        with st.form("add_shoe_form"):
            s_name = st.text_input("Shoe Model", placeholder="e.g., Nike Pegasus 41")
            s_init = st.number_input("Starting Miles", 0.0, 1000.0, 0.0, 5.0)
            if st.form_submit_button("Add Shoe"):
                if s_name.strip():
                    cur.execute("INSERT INTO shoes (username, shoe_name, initial_miles) VALUES (?, ?, ?)", (username, s_name.strip(), float(s_init)))
                    conn.commit()
                    safe_sync(conn)
                    st.success("Added!")
                    st.rerun()

        if my_shoes:
            for s_id, s_nm, s_ini in my_shoes:
                logged_on_shoe = sum(float(r[2]) for r in my_runs if r[5] == s_nm)
                total_shoe_mi = round(float(s_ini) + logged_on_shoe, 1)
                st.write(f"**{s_nm}** — `{total_shoe_mi} / 400 mi`")
                st.progress(min(total_shoe_mi / 400.0, 1.0))


# ---------------------------------------------------------
# Tab 7: Splits, VDOT, 7-Day Plan, Weather & Rival Ghost Lap Timer
# ---------------------------------------------------------
with tab_calc:
    render_splits_and_vdot_tools(
        default_5k_pr=pr_5k if pr_5k else "18:30",
        target_weekly_miles=weekly_goal,
        rival_ghost_options=rival_ghost_options,
    )
