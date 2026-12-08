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
        CREATE TABLE IF NOT EXISTS rival_challenges (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            creator TEXT NOT NULL,
            rival TEXT NOT NULL,
            title TEXT NOT NULL,
            challenge_type TEXT NOT NULL,
            target_val REAL NOT NULL,
            week_start TEXT NOT NULL,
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


def build_daily_race_df(my_runs, riv_runs_all, week_start_dt, my_name: str, rival_name: str) -> pd.DataFrame:
    """Builds a Mon–Sun cumulative weekly mileage dataframe comparing you and your rival."""
    day_names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    rows = []
    cum_me = 0.0
    cum_riv = 0.0
    for idx, d_lbl in enumerate(day_names):
        day_dt = week_start_dt + timedelta(days=idx)
        m_day = sum(float(r[2]) for r in my_runs if parse_run_date_safe(r[1]) == day_dt)
        r_day = sum(float(x[1]) for x in riv_runs_all if parse_run_date_safe(x[0]) == day_dt)
        cum_me = round(cum_me + m_day, 1)
        cum_riv = round(cum_riv + r_day, 1)
        rows.append({
            "Day": f"{idx + 1}. {d_lbl}",
            my_name: cum_me,
            rival_name: cum_riv,
        })
    return pd.DataFrame(rows).set_index("Day")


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
# Logged-In Runner Dashboard
# ---------------------------------------------------------
username = st.session_state["user"]
conn = get_db(sync_first=True)
cur = conn.cursor()

cur.execute(
    "SELECT team, pr_1600, pr_3200, pr_5k, rival, "
    "COALESCE(rivals_list, '[]'), COALESCE(contest_mode, 'Weekly Mileage'), COALESCE(weekly_goal, 25.0), "
    "COALESCE(goal_race_name, ''), COALESCE(goal_race_date, ''), COALESCE(pr_100, ''), COALESCE(pr_400, ''), "
    "COALESCE(pr_200, ''), COALESCE(pr_800, ''), COALESCE(pr_1200, ''), COALESCE(pr_3mi, ''), "
    "COALESCE(pr_half, ''), COALESCE(pr_marathon, ''), COALESCE(pr_custom_event, ''), COALESCE(pr_custom_time, ''), "
    "COALESCE(last_pr_sync, ''), COALESCE(pr_locked, 0) "
    "FROM users WHERE username = ?",
    (username,),
)
prof = cur.fetchone()
team = prof[0] or ""
pr_16 = prof[1] or ""
pr_32 = prof[2] or ""
pr_5 = prof[3] or ""
primary_rival = prof[4] or ""
try:
    rivals_list = json.loads(prof[5]) if prof[5] else []
except Exception:
    rivals_list = []
if primary_rival and primary_rival not in rivals_list:
    rivals_list.insert(0, primary_rival)

contest_mode = prof[6] or "Weekly Mileage"
weekly_goal = float(prof[7] or 25.0)
goal_race_name = prof[8] or ""
goal_race_date = prof[9] or ""
pr_100 = prof[10] or ""
pr_400 = prof[11] or ""
pr_200 = prof[12] or ""
pr_800 = prof[13] or ""
pr_1200 = prof[14] or ""
pr_3mi = prof[15] or ""
pr_half = prof[16] or ""
pr_marathon = prof[17] or ""
pr_custom_event = prof[18] or ""
pr_custom_time = prof[19] or ""
my_last_pr_sync = prof[20] or ""
my_pr_locked = int(prof[21] or 0)

my_all_prs = {
    "100m": pr_100,
    "200m": pr_200,
    "400m": pr_400,
    "800m": pr_800,
    "1200m": pr_1200,
    "1600m": pr_16,
    "3 Mile": pr_3mi,
    "5K": pr_5,
    "Half Marathon": pr_half,
    "Marathon": pr_marathon,
    "Custom": pr_custom_time,
}

today = get_local_today()
week_start = get_week_start(today)

cur.execute("""
    SELECT id, run_date, miles, minutes, notes, COALESCE(shoe, ''),
           start_lat, start_lon, end_lat, end_lon, COALESCE(route_coords, ''),
           COALESCE(rpe, 5), COALESCE(soreness, 'Fresh'), COALESCE(elev_gain_ft, 0.0),
           COALESCE(surface, 'Road'), COALESCE(photo_b64, ''), COALESCE(is_public, 1)
    FROM runs
    WHERE username = ?
    ORDER BY run_date DESC, id DESC
""", (username,))
my_runs = cur.fetchall()

my_total_miles = round(sum(float(r[2]) for r in my_runs), 1)
my_week_runs = [r for r in my_runs if parse_run_date_safe(r[1]) >= week_start]
my_week_miles = round(sum(float(r[2]) for r in my_week_runs), 1)
my_week_days = len({str(r[1])[:10] for r in my_week_runs})
my_week_best_pts = compute_best_weekly_effort_points([(r[1], r[2], r[3]) for r in my_runs], week_start)
my_streak = calculate_streak([r[1] for r in my_runs])
my_badges = compute_earned_badges(my_total_miles, my_streak, len(my_runs))

riv_total_miles = 0.0
riv_week_miles = 0.0
riv_week_days = 0
riv_week_best_pts = 0.0
riv_streak = 0
riv_badges = []
riv_team = ""
riv_all_prs = {}
riv_last_pr_sync = ""
riv_pr_locked = 0
riv_runs_all = []
series_w, series_l, series_t = 0, 0, 0
my_last_wk_mi, riv_last_wk_mi = 0.0, 0.0

if primary_rival:
    auto_sync_athlete_prs(conn, cur, primary_rival, force=False, respect_manual_lock=True)
    cur.execute(
        "SELECT team, pr_1600, pr_3200, pr_5k, COALESCE(pr_100, ''), COALESCE(pr_400, ''), "
        "COALESCE(pr_200, ''), COALESCE(pr_800, ''), COALESCE(pr_1200, ''), COALESCE(pr_3mi, ''), "
        "COALESCE(pr_half, ''), COALESCE(pr_marathon, ''), COALESCE(pr_custom_event, ''), COALESCE(pr_custom_time, ''), "
        "COALESCE(last_pr_sync, ''), COALESCE(pr_locked, 0) "
        "FROM users WHERE username = ?",
        (primary_rival,),
    )
    r_prof = cur.fetchone()
    if r_prof:
        riv_team = r_prof[0] or ""
        riv_last_pr_sync = r_prof[14] or ""
        riv_pr_locked = int(r_prof[15] or 0)
        riv_all_prs = {
            "100m": r_prof[4] or "",
            "200m": r_prof[6] or "",
            "400m": r_prof[5] or "",
            "800m": r_prof[7] or "",
            "1200m": r_prof[8] or "",
            "1600m": r_prof[1] or "",
            "3 Mile": r_prof[9] or "",
            "5K": r_prof[3] or "",
            "Half Marathon": r_prof[10] or "",
            "Marathon": r_prof[11] or "",
            "Custom": r_prof[13] or "",
        }
    cur.execute("SELECT run_date, miles, minutes FROM runs WHERE username = ?", (primary_rival,))
    riv_runs_all = cur.fetchall()
    riv_total_miles = round(sum(float(x[1]) for x in riv_runs_all), 1)
    riv_wk_rows = [x for x in riv_runs_all if parse_run_date_safe(x[0]) >= week_start]
    riv_week_miles = round(sum(float(x[1]) for x in riv_wk_rows), 1)
    riv_week_days = len({str(x[0])[:10] for x in riv_wk_rows})
    riv_week_best_pts = compute_best_weekly_effort_points(riv_runs_all, week_start)
    riv_streak = calculate_streak([x[0] for x in riv_runs_all])
    riv_badges = compute_earned_badges(riv_total_miles, riv_streak, len(riv_runs_all))
    series_w, series_l, series_t = compute_rivalry_series_record(my_runs, riv_runs_all, today, weeks_back=8)
    my_last_wk_mi, riv_last_wk_mi = compute_last_week_recap(my_runs, riv_runs_all, today)


def get_contest_values(mode_str: str):
    if mode_str == "Active Days":
        return float(my_week_days), float(riv_week_days), "days"
    if mode_str == "Best Effort Points":
        return float(my_week_best_pts), float(riv_week_best_pts), "pts"
    return float(my_week_miles), float(riv_week_miles), "mi"


# Top User Header & Rivalry Banner
top_l, top_r = st.columns([4, 1.1])
with top_l:
    team_label = f" • **{team}**" if team else ""
    streak_label = f" • **{my_streak}d Streak**" if my_streak > 0 else ""
    st.markdown(f"### **{username}**{team_label}{streak_label}")
    if my_badges:
        st.caption("Badges: " + " • ".join(my_badges))

with top_r:
    if st.button("Sign Out", use_container_width=True):
        st.session_state["user"] = None
        st.session_state["clear_remember_token"] = True
        st.rerun()

# Expanded Split-Screen Hero Rivalry Banner
if primary_rival:
    my_score, riv_score, unit_lbl = get_contest_values(contest_mode)
    gap = round(my_score - riv_score, 1)
    if gap > 0:
        status_txt = f"YOU LEAD BY +{gap} {unit_lbl.upper()}"
        status_bg = "#dcfce7"
        status_border = "#16a34a"
    elif gap < 0:
        status_txt = f"TRAILING BY {abs(gap)} {unit_lbl.upper()}"
        status_bg = "#fee2e2"
        status_border = "#dc2626"
    else:
        status_txt = f"ALL TIED AT {my_score} {unit_lbl.upper()}"
        status_bg = "#e0f2fe"
        status_border = "#0284c7"

    my_team_sub = team if team else "Independent Runner"
    riv_team_sub = riv_team if riv_team else "Athletic.net Rival"
    my_badge_sub = " • ".join(my_badges[:3]) if my_badges else "Building momentum"
    riv_badge_sub = " • ".join(riv_badges[:3]) if riv_badges else "Synced PR rival"

    st.markdown(
        f"""
        <div class="white-card" style="background-color: #FFFFFF; border: 2px solid #000000; border-radius: 12px; padding: 1rem 1.25rem; margin: 0.4rem 0 0.6rem 0;">
            <div style="display: flex; justify-content: space-between; align-items: center; border-bottom: 1px solid #cbd5e1; padding-bottom: 0.5rem; margin-bottom: 0.75rem; flex-wrap: wrap; gap: 6px;">
                <span style="font-size: 0.85rem; font-weight: 700; text-transform: uppercase; letter-spacing: 0.04em;">
                    HEAD-TO-HEAD RIVALRY • {contest_mode.upper()}
                </span>
                <span style="background: {status_bg}; border: 1px solid {status_border}; border-radius: 999px; padding: 0.2rem 0.75rem; font-size: 0.82rem; font-weight: 800;">
                    {status_txt}
                </span>
                <span style="font-size: 0.85rem; font-weight: 700;">
                    8-Wk Series: {series_w}W - {series_l}L - {series_t}T
                </span>
            </div>
            <div style="display: grid; grid-template-columns: 1fr auto 1fr; gap: 1rem; align-items: center;">
                <div style="background: #f8fafc; border: 1px solid #94a3b8; border-radius: 8px; padding: 0.75rem 0.9rem;">
                    <div style="font-size: 0.75rem; font-weight: 700; text-transform: uppercase; opacity: 0.75;">YOU • {my_team_sub}</div>
                    <div style="font-size: 1.25rem; font-weight: 800; margin-top: 2px;">{username}</div>
                    <div style="font-size: 1.65rem; font-weight: 800; margin-top: 4px;">{my_score} <span style="font-size: 0.95rem; font-weight: 600;">{unit_lbl}</span></div>
                    <div style="font-size: 0.8rem; margin-top: 4px;">Streak: <strong>{my_streak}d</strong> • Season: <strong>{my_total_miles} mi</strong></div>
                    <div style="font-size: 0.75rem; margin-top: 2px; opacity: 0.8;">{my_badge_sub}</div>
                </div>
                <div style="text-align: center; font-weight: 900; font-size: 1.35rem; padding: 0 0.25rem;">
                    VS
                </div>
                <div style="background: #f8fafc; border: 1px solid #94a3b8; border-radius: 8px; padding: 0.75rem 0.9rem; text-align: right;">
                    <div style="font-size: 0.75rem; font-weight: 700; text-transform: uppercase; opacity: 0.75;">RIVAL • {riv_team_sub}</div>
                    <div style="font-size: 1.25rem; font-weight: 800; margin-top: 2px;">{primary_rival}</div>
                    <div style="font-size: 1.65rem; font-weight: 800; margin-top: 4px;">{riv_score} <span style="font-size: 0.95rem; font-weight: 600;">{unit_lbl}</span></div>
                    <div style="font-size: 0.8rem; margin-top: 4px;">Streak: <strong>{riv_streak}d</strong> • Season: <strong>{riv_total_miles} mi</strong></div>
                    <div style="font-size: 0.75rem; margin-top: 2px; opacity: 0.8;">{riv_badge_sub}</div>
                </div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
    total_bar = max(my_score + riv_score, 0.1)
    st.progress(min(max(my_score / total_bar, 0.05), 0.95))

    b_col1, b_col2, b_col3 = st.columns([1.4, 1.3, 1.3])
    with b_col1:
        with st.popover("Quick Taunt / Challenge", use_container_width=True):
            q_taunt = st.selectbox(
                "Pick Taunt",
                [
                    f"Just put miles in the bank—your move, {primary_rival}!",
                    f"I'm taking the weekly crown before Sunday night.",
                    f"Bet you can't beat my pace on today's workout.",
                    "Custom message...",
                ],
                key="hero_quick_taunt_sel",
            )
            custom_hero_msg = ""
            if q_taunt == "Custom message...":
                custom_hero_msg = st.text_input("Your Message", key="hero_custom_taunt_in")
            if st.button("Send Now", type="primary", use_container_width=True, key="hero_send_taunt_btn"):
                final_t = custom_hero_msg.strip() if q_taunt == "Custom message..." else q_taunt
                if final_t:
                    cur.execute(
                        "INSERT INTO nudges (sender, receiver, message, created_at) VALUES (?, ?, ?, ?)",
                        (username, primary_rival, final_t, get_local_now().strftime("%b %d %I:%M%p")),
                    )
                    conn.commit()
                    safe_sync(conn)
                    st.success(f"Sent to {primary_rival}!")

    with b_col2:
        hero_card_png = generate_story_card_png(
            f"{username} vs {primary_rival}",
            f"{contest_mode} • Series {series_w}W-{series_l}L-{series_t}T",
            [
                (f"{username} ({my_team_sub})", f"{my_score} {unit_lbl} this week • {my_streak}d streak"),
                (f"{primary_rival} ({riv_team_sub})", f"{riv_score} {unit_lbl} this week • {riv_streak}d streak"),
                ("Weekly Margin", status_txt),
                ("Season Volume", f"{my_total_miles} mi vs {riv_total_miles} mi"),
            ],
        )
        if hero_card_png:
            st.download_button(
                "Share Matchup Card",
                data=hero_card_png,
                file_name=f"rivalry_{username}_vs_{primary_rival}.png",
                mime="image/png",
                use_container_width=True,
                key="hero_share_card_btn",
            )

    with b_col3:
        if my_last_wk_mi > 0 or riv_last_wk_mi > 0:
            st.caption(f"Last week: You **{my_last_wk_mi} mi** vs {primary_rival} **{riv_last_wk_mi} mi**")
        else:
            st.caption("Open **Rivals** tab below for Race Chart, Virtual Race & Challenges")

cur.execute("SELECT sender, message, created_at FROM nudges WHERE receiver = ? ORDER BY id DESC LIMIT 3", (username,))
inbox_nudges = cur.fetchall()
if inbox_nudges:
    with st.expander(f"Challenges ({len(inbox_nudges)})", expanded=False):
        for s_user, s_msg, s_time in inbox_nudges:
            st.write(f"**{s_user}** ({s_time}): {s_msg}")

# ---------------------------------------------------------
# 5 Focused Navigation Tabs
# ---------------------------------------------------------
tab_log, tab_rivals, tab_feed, tab_tools, tab_profile = st.tabs([
    "Log Run",
    "Rivals",
    "Feed & Team",
    "Tools & Standards",
    "PRs & Gear",
])

# =========================================================
# TAB 1: LOG RUN
# =========================================================
with tab_log:
    left_log, right_log = st.columns([1.2, 1])

    with left_log:
        st.subheader("Log a Run")

        preset_cols = st.columns(len(WORKOUT_PRESETS))
        for idx, p_name in enumerate(WORKOUT_PRESETS.keys()):
            if preset_cols[idx].button(p_name, use_container_width=True, key=f"preset_btn_{p_name}"):
                p_data = WORKOUT_PRESETS[p_name]
                st.session_state["log_mi_val"] = p_data["miles"]
                st.session_state["log_min_val"] = p_data["minutes"]
                st.session_state["log_surf_val"] = p_data["surface"]
                st.session_state["log_rpe_val"] = p_data["rpe"]
                st.session_state["log_notes_val"] = p_data["notes"]

        cur.execute("SELECT shoe_name FROM shoes WHERE username = ?", (username,))
        user_shoes = ["None"] + [s[0] for s in cur.fetchall()]

        if "log_mi_val" not in st.session_state:
            st.session_state["log_mi_val"] = 4.0
        if "log_min_val" not in st.session_state:
            st.session_state["log_min_val"] = 30.0
        if "log_surf_val" not in st.session_state:
            st.session_state["log_surf_val"] = "Road"
        if "log_rpe_val" not in st.session_state:
            st.session_state["log_rpe_val"] = 5
        if "log_notes_val" not in st.session_state:
            st.session_state["log_notes_val"] = ""

        with st.expander("Draw Route on Map (Optional)", expanded=False):
            render_interactive_route_mapper()
            drawn_route_json = st.text_input(
                "Paste Route Code",
                placeholder='{"miles": 4.25, "coords": [...]}',
                key="drawn_route_payload",
            )

        with st.form("log_run_form", clear_on_submit=True):
            c_dt, c_mi, c_min = st.columns(3)
            with c_dt:
                r_date = st.date_input("Date", value=today)
            with c_mi:
                r_miles = st.number_input("Miles", min_value=0.1, max_value=100.0, value=float(st.session_state["log_mi_val"]), step=0.1)
            with c_min:
                r_mins = st.number_input("Minutes", min_value=0.5, max_value=1000.0, value=float(st.session_state["log_min_val"]), step=0.5)

            c_surf, c_rpe, c_shoe = st.columns(3)
            with c_surf:
                surf_opts = ["Road", "Track", "Grass / XC", "Dirt / Trail", "Treadmill"]
                default_surf_idx = surf_opts.index(st.session_state["log_surf_val"]) if st.session_state["log_surf_val"] in surf_opts else 0
                r_surface = st.selectbox("Surface", surf_opts, index=default_surf_idx)
            with c_rpe:
                r_rpe = st.slider("Effort (RPE 1–10)", 1, 10, int(st.session_state["log_rpe_val"]))
            with c_shoe:
                r_shoe = st.selectbox("Shoes", user_shoes)

            r_notes = st.text_input("Workout Notes", value=st.session_state["log_notes_val"], placeholder="e.g., 6x1000m @ 5K pace, felt smooth")

            with st.expander("Optional Photo & Privacy", expanded=False):
                run_photo = st.file_uploader("Upload Photo", type=["png", "jpg", "jpeg"])
                is_pub = st.checkbox("Share on public feed", value=True)

            if st.form_submit_button("Save Run", type="primary", use_container_width=True):
                shoe_val = "" if r_shoe == "None" else r_shoe
                photo_encoded = ""
                if run_photo is not None and HAS_PIL:
                    img_p = Image.open(run_photo).convert("RGB")
                    img_p.thumbnail((800, 800))
                    buf_p = io.BytesIO()
                    img_p.save(buf_p, format="JPEG", quality=75)
                    photo_encoded = base64.b64encode(buf_p.getvalue()).decode("utf-8")

                final_miles = float(r_miles)
                s_lat = s_lon = e_lat = e_lon = None
                route_coords_str = ""
                raw_drawn = st.session_state.get("drawn_route_payload", "").strip()
                if raw_drawn:
                    try:
                        parsed_draw = json.loads(raw_drawn)
                        pts_draw = parsed_draw.get("coords", [])
                        if len(pts_draw) >= 2:
                            s_lat, s_lon = float(pts_draw[0][0]), float(pts_draw[0][1])
                            e_lat, e_lon = float(pts_draw[-1][0]), float(pts_draw[-1][1])
                            route_coords_str = json.dumps(pts_draw)
                            if parsed_draw.get("miles") and float(parsed_draw["miles"]) > 0:
                                final_miles = float(parsed_draw["miles"])
                    except Exception:
                        pass

                cur.execute(
                    "INSERT INTO runs (username, run_date, miles, minutes, notes, shoe, start_lat, start_lon, end_lat, end_lon, route_coords, rpe, soreness, surface, photo_b64, is_public) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        username,
                        str(r_date),
                        final_miles,
                        float(r_mins),
                        r_notes.strip(),
                        shoe_val,
                        s_lat,
                        s_lon,
                        e_lat,
                        e_lon,
                        route_coords_str,
                        int(r_rpe),
                        "Fresh",
                        r_surface,
                        photo_encoded,
                        1 if is_pub else 0,
                    ),
                )
                conn.commit()
                safe_sync(conn)

                pr_alert = check_and_record_automatic_pr(conn, cur, username, final_miles, float(r_mins), str(r_date), my_all_prs)
                if pr_alert:
                    st.balloons()
                    st.success(pr_alert)
                else:
                    st.success(f"Logged {final_miles} mi in {r_mins} min.")
                st.rerun()

        with st.expander("Import Strava Data (.ZIP or .CSV) or Watch (.GPX)", expanded=False):
            imp_strava, imp_gpx = st.tabs(["Import Strava Data", "Watch GPX File"])
            with imp_strava:
                st.caption("Upload your Strava account export `.ZIP` (or `activities.csv`) to import runs and GPS routes.")
                strava_file = st.file_uploader("Upload Strava ZIP or CSV", type=["zip", "csv"], key="strava_bulk_up")
                if strava_file is not None:
                    if st.button("Import Strava Runs", type="primary", use_container_width=True):
                        with st.spinner("Reading Strava archive..."):
                            imported_list = parse_strava_bulk_export(strava_file)
                        if not imported_list:
                            st.warning("No running activities found in that file.")
                        else:
                            existing_keys = {(str(r[1])[:10], round(float(r[2]), 2), round(float(r[3]), 1)) for r in my_runs}
                            added_cnt = 0
                            for item in imported_list:
                                k = (item["run_date"], round(item["miles"], 2), round(item["minutes"], 1))
                                if k in existing_keys:
                                    continue
                                existing_keys.add(k)
                                cur.execute(
                                    "INSERT INTO runs (username, run_date, miles, minutes, notes, shoe, start_lat, start_lon, end_lat, end_lon, route_coords, elev_gain_ft, surface, is_public) "
                                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)",
                                    (
                                        username,
                                        item["run_date"],
                                        item["miles"],
                                        item["minutes"],
                                        item["notes"],
                                        item["shoe"],
                                        item["start_lat"],
                                        item["start_lon"],
                                        item["end_lat"],
                                        item["end_lon"],
                                        item["route_coords"],
                                        item["elev_gain_ft"],
                                        "Road",
                                    ),
                                )
                                added_cnt += 1
                            conn.commit()
                            safe_sync(conn)
                            st.success(f"Imported {added_cnt} new runs from Strava!")
                            st.rerun()

            with imp_gpx:
                gpx_up = st.file_uploader("Upload .GPX file", type=["gpx"], key="watch_gpx_up")
                if gpx_up is not None:
                    parsed = parse_gpx_file(gpx_up)
                    if parsed:
                        st.write(f"**{parsed['title']}** — `{parsed['miles']} mi` • `{parsed['minutes']} min` • `+{int(parsed['elev_gain_ft'])} ft`")
                        if not parsed["map_df"].empty:
                            st.map(parsed["map_df"], zoom=13, use_container_width=True)
                        if st.button("Save GPX Workout", type="primary", use_container_width=True):
                            cur.execute(
                                "INSERT INTO runs (username, run_date, miles, minutes, notes, start_lat, start_lon, end_lat, end_lon, route_coords, elev_gain_ft, is_public) "
                                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)",
                                (
                                    username,
                                    str(parsed["date"]),
                                    float(parsed["miles"]),
                                    float(parsed["minutes"] or 25.0),
                                    parsed["title"],
                                    parsed["start_lat"],
                                    parsed["start_lon"],
                                    parsed["end_lat"],
                                    parsed["end_lon"],
                                    json.dumps(parsed["route_coords"]),
                                    float(parsed["elev_gain_ft"]),
                                ),
                            )
                            conn.commit()
                            safe_sync(conn)
                            st.success("GPX workout saved!")
                            st.rerun()

    with right_log:
        st.subheader("Weekly Progress & Log")
        m1, m2, m3 = st.columns(3)
        m1.metric("This Week", f"{my_week_miles} mi")
        m2.metric("Goal", f"{weekly_goal} mi")
        m3.metric("Season Total", f"{my_total_miles} mi")
        st.progress(min(my_week_miles / max(weekly_goal, 1.0), 1.0))

        cur.execute("""
            SELECT r.run_date, r.miles, r.minutes, r.notes, r.route_coords
            FROM runs r
            JOIN users u ON r.username = u.username
            WHERE COALESCE(r.is_public, 1) = 1 AND r.route_coords != ''
            ORDER BY r.id DESC
            LIMIT 10
        """)
        saved_routes = cur.fetchall()
        if saved_routes:
            with st.expander("Explore Local Routes", expanded=False):
                route_labels = [f"{sr[0]} — {sr[1]} mi ({sr[3] or 'Mapped Run'})" for sr in saved_routes]
                sel_rt = st.selectbox("Select Route", range(len(route_labels)), format_func=lambda i: route_labels[i], key="explore_rt_sel")
                try:
                    coords_list = json.loads(saved_routes[sel_rt][4])
                    if coords_list:
                        st.map(pd.DataFrame(coords_list, columns=["lat", "lon"]), zoom=13, use_container_width=True)
                except Exception:
                    pass

        if my_runs:
            df_my = pd.DataFrame(
                [
                    {
                        "Date": r[1],
                        "Miles": r[2],
                        "Min": r[3],
                        "Pace": f"{format_seconds_to_pace((float(r[3]) * 60.0) / max(float(r[2]), 0.01))}/mi",
                        "Surface": r[14],
                        "Notes": r[4],
                    }
                    for r in my_runs
                ]
            )
            st.dataframe(df_my, use_container_width=True, hide_index=True)

            with st.expander("Delete a Run", expanded=False):
                del_opts = {f"{r[1]} — {r[2]} mi ({r[4] or 'Run'})": r[0] for r in my_runs[:25]}
                pick_del = st.selectbox("Select Run", list(del_opts.keys()))
                if st.button("Delete Selected Run", type="secondary"):
                    cur.execute("DELETE FROM runs WHERE id = ? AND username = ?", (del_opts[pick_del], username))
                    conn.commit()
                    safe_sync(conn)
                    st.rerun()
        else:
            st.caption("No runs logged yet.")


# =========================================================
# TAB 2: RIVALS (EXPANDED HEAD-TO-HEAD ARENA)
# =========================================================
with tab_rivals:
    if primary_rival:
        st.subheader(f"Rivalry Arena: {username} vs. {primary_rival}")

        arena_race, arena_pr, arena_bets, arena_feed = st.tabs([
            "Weekly Race & Catch-Up",
            "Virtual Race & PRs",
            "Custom Rival Challenges",
            "Rival Runs & Trash Talk",
        ])

        # --- ARENA SUBTAB 1: WEEKLY RACE & CATCH-UP ---
        with arena_race:
            st.markdown("#### Mon–Sun Cumulative Mileage Race")
            daily_df = build_daily_race_df(my_runs, riv_runs_all, week_start, username, primary_rival)
            st.line_chart(daily_df, use_container_width=True)

            c_stat1, c_stat2, c_stat3 = st.columns(3)
            c_stat1.metric("Your Weekly Miles", f"{my_week_miles} mi", delta=f"{round(my_week_miles - riv_week_miles, 1):+.1f} mi vs rival")
            c_stat2.metric(f"{primary_rival}'s Miles", f"{riv_week_miles} mi")
            days_left = max(1, 7 - today.weekday())
            c_stat3.metric("Days Left in Week", f"{days_left} days")

            if my_week_miles < riv_week_miles:
                deficit_mi = round(riv_week_miles - my_week_miles, 1)
                per_day_needed = round((deficit_mi + 0.5) / days_left, 1)
                st.info(
                    f"**Catch-Up Plan:** You are **{deficit_mi} mi** behind {primary_rival}. "
                    f"Log **{per_day_needed} mi/day** over the remaining {days_left} day(s) to take the lead before Sunday night!"
                )
            elif my_week_miles > riv_week_miles:
                lead_mi = round(my_week_miles - riv_week_miles, 1)
                st.success(
                    f"**Defending the Lead:** You hold a **+{lead_mi} mi** cushion over {primary_rival}. "
                    f"Stay consistent over the next {days_left} day(s) to lock in another weekly W!"
                )
            else:
                st.info(f"**Dead Even:** Both you and {primary_rival} are tied at **{my_week_miles} mi**. Your next run breaks the deadlock!")

            with st.expander("Switch Active Rival or Contest Mode", expanded=False):
                sw1, sw2, sw3 = st.columns([1.4, 1.4, 1])
                with sw1:
                    if rivals_list:
                        sel_active_riv = st.selectbox(
                            "Active Rival",
                            rivals_list,
                            index=rivals_list.index(primary_rival) if primary_rival in rivals_list else 0,
                            key="arena_active_riv_sel",
                        )
                    else:
                        sel_active_riv = primary_rival
                with sw2:
                    sel_mode = st.selectbox(
                        "Contest Mode",
                        CONTEST_MODES,
                        index=CONTEST_MODES.index(contest_mode) if contest_mode in CONTEST_MODES else 0,
                        key="arena_contest_mode_sel",
                    )
                with sw3:
                    st.write("")
                    st.write("")
                    if st.button("Update Matchup", type="primary", use_container_width=True, key="arena_update_matchup_btn"):
                        cur.execute(
                            "UPDATE users SET rival = ?, contest_mode = ? WHERE username = ?",
                            (sel_active_riv, sel_mode, username),
                        )
                        conn.commit()
                        safe_sync(conn)
                        st.rerun()

        # --- ARENA SUBTAB 2: VIRTUAL RACE SIMULATOR & PR BREAKDOWN ---
        with arena_pr:
            st.markdown("#### Head-to-Head Virtual Race Simulator")
            sim_events = [ev for ev in STANDARD_EVENTS if ev != "Custom" and my_all_prs.get(ev) and riv_all_prs.get(ev)]
            if not sim_events:
                sim_events = ["1600m", "3 Mile", "5K"]

            vr1, vr2 = st.columns([1.2, 2.0])
            with vr1:
                sim_ev = st.selectbox("Simulate Race Distance", sim_events, key="vr_sim_ev_sel")
                my_sim_str = my_all_prs.get(sim_ev) or DEFAULT_EVENT_MARKS.get(sim_ev, "4:55")
                riv_sim_str = riv_all_prs.get(sim_ev) or DEFAULT_EVENT_MARKS.get(sim_ev, "4:55")
                st.caption(f"Your mark: **{my_sim_str}** • {primary_rival}: **{riv_sim_str}**")

            with vr2:
                m_s = parse_time_to_seconds(my_sim_str)
                r_s = parse_time_to_seconds(riv_sim_str)
                dist_m = ALL_RACE_DISTANCES.get(sim_ev, 1600.0)
                if m_s and r_s and m_s > 0 and r_s > 0:
                    time_diff = round(r_s - m_s, 2)
                    faster_sec = min(m_s, r_s)
                    slower_sec = max(m_s, r_s)
                    slower_speed = dist_m / slower_sec
                    margin_meters = round(abs(time_diff) * slower_speed, 1)

                    if time_diff > 0:
                        st.success(
                            f"**Projected Winner: {username}** by **{abs(time_diff):.2f}s** "
                            f"(~**{margin_meters} meters** ahead at the finish line!)"
                        )
                    elif time_diff < 0:
                        st.warning(
                            f"**Projected Winner: {primary_rival}** by **{abs(time_diff):.2f}s** "
                            f"(~**{margin_meters} meters** ahead — shave **{abs(time_diff) + 0.2:.1f}s** to win!)"
                        )
                    else:
                        st.info("**Photo Finish!** Exact tie to the hundredth of a second.")

                    st.caption(
                        f"Ghost Pace Target: **{format_seconds_to_pace((faster_sec / dist_m) * 400.0, True)}** per 400m "
                        f"({format_seconds_to_pace((faster_sec / dist_m) * 1609.344)}/mi)"
                    )

            st.divider()
            sync_hdr_l, sync_hdr_r = st.columns([3, 1.3])
            with sync_hdr_l:
                st.markdown("#### Full 11-Event PR Tale of the Tape")
                sync_caption = f"Last synced: `{riv_last_pr_sync[:10]}`" if riv_last_pr_sync else "Auto-synced from Athletic.net"
                if riv_pr_locked:
                    sync_caption += " • Manual override active"
                st.caption(sync_caption)
            with sync_hdr_r:
                if st.button("Sync Rival PRs Now", use_container_width=True, key="force_sync_rival_prs_btn"):
                    with st.spinner(f"Syncing {primary_rival}'s latest PRs..."):
                        auto_sync_athlete_prs(
                            conn,
                            cur,
                            primary_rival,
                            school_hint=riv_team,
                            force=True,
                            respect_manual_lock=False,
                        )
                        safe_sync(conn)
                    st.rerun()

            comp_rows = []
            for ev in STANDARD_EVENTS:
                ev_label = (pr_custom_event or "Custom") if ev == "Custom" else ev
                m_val = my_all_prs.get(ev, "")
                r_val = riv_all_prs.get(ev, "")
                if m_val or r_val:
                    ms = parse_time_to_seconds(m_val)
                    rs = parse_time_to_seconds(r_val)
                    edge = "—"
                    if ms and rs:
                        d = round(rs - ms, 2)
                        edge = f"{username} (-{abs(d):.2f}s)" if d > 0 else (f"{primary_rival} (-{abs(d):.2f}s)" if d < 0 else "Tied")
                    comp_rows.append({"Event": ev_label, username: m_val or "—", primary_rival: r_val or "—", "Edge": edge})

            if comp_rows:
                st.dataframe(pd.DataFrame(comp_rows), use_container_width=True, hide_index=True)

            with st.expander("Manually Edit Rival's PR", expanded=False):
                e_c1, e_c2, e_c3 = st.columns([1.2, 1.2, 1])
                with e_c1:
                    edit_riv_ev = st.selectbox("Event", [e for e in STANDARD_EVENTS if e != "Custom"], index=5, key="edit_riv_ev_sel")
                with e_c2:
                    edit_riv_mark = st.text_input("Time", value=riv_all_prs.get(edit_riv_ev, ""), placeholder="e.g., 4:42.50", key="edit_riv_mark_in")
                with e_c3:
                    st.write("")
                    st.write("")
                    if st.button("Save Rival PR", use_container_width=True):
                        db_col = EVENT_TO_DB_COL.get(edit_riv_ev, "pr_1600")
                        cur.execute(
                            f"UPDATE users SET {db_col} = ?, pr_locked = 1 WHERE username = ?",
                            (edit_riv_mark.strip(), primary_rival),
                        )
                        conn.commit()
                        safe_sync(conn)
                        st.success(f"Updated {primary_rival}'s {edit_riv_ev} PR.")
                        st.rerun()

        # --- ARENA SUBTAB 3: CUSTOM RIVAL CHALLENGES ---
        with arena_bets:
            st.markdown("#### Custom Weekly Head-to-Head Challenges")
            st.caption("Create a custom weekly challenge against your rival—progress updates automatically from logged runs.")

            with st.form("create_rival_challenge_form", clear_on_submit=True):
                ch1, ch2, ch3 = st.columns([1.6, 1.3, 1.0])
                with ch1:
                    ch_title = st.text_input("Challenge Name", placeholder="e.g., First to 30 Miles or 5-Day Streak")
                with ch2:
                    ch_type = st.selectbox(
                        "Metric",
                        ["Weekly Mileage Target", "Active Days Target", "Longest Single Run (mi)"],
                    )
                with ch3:
                    ch_target = st.number_input("Target", min_value=1.0, max_value=200.0, value=30.0, step=1.0)

                if st.form_submit_button("Launch Challenge", type="primary", use_container_width=True):
                    title_clean = ch_title.strip() or f"{ch_type}: {ch_target}"
                    cur.execute(
                        "INSERT INTO rival_challenges (creator, rival, title, challenge_type, target_val, week_start, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (
                            username,
                            primary_rival,
                            title_clean,
                            ch_type,
                            float(ch_target),
                            str(week_start),
                            get_local_now().strftime("%b %d"),
                        ),
                    )
                    cur.execute(
                        "INSERT INTO nudges (sender, receiver, message, created_at) VALUES (?, ?, ?, ?)",
                        (
                            username,
                            primary_rival,
                            f"New Weekly Challenge: {title_clean} (Target: {ch_target})",
                            get_local_now().strftime("%b %d %I:%M%p"),
                        ),
                    )
                    conn.commit()
                    safe_sync(conn)
                    st.success("Challenge created and sent to your rival!")
                    st.rerun()

            cur.execute(
                "SELECT id, creator, title, challenge_type, target_val, week_start FROM rival_challenges "
                "WHERE ((creator = ? AND rival = ?) OR (creator = ? AND rival = ?)) AND week_start = ? "
                "ORDER BY id DESC",
                (username, primary_rival, primary_rival, username, str(week_start)),
            )
            active_challenges = cur.fetchall()

            my_longest_wk = max([float(r[2]) for r in my_week_runs], default=0.0)
            riv_wk_list = [x for x in riv_runs_all if parse_run_date_safe(x[0]) >= week_start]
            riv_longest_wk = max([float(x[1]) for x in riv_wk_list], default=0.0)

            if active_challenges:
                for ch_id, ch_cr, ch_ti, ch_ty, ch_tg, _ in active_challenges:
                    tg = float(ch_tg)
                    if ch_ty == "Active Days Target":
                        my_v, riv_v, u_s = float(my_week_days), float(riv_week_days), "days"
                    elif ch_ty == "Longest Single Run (mi)":
                        my_v, riv_v, u_s = round(my_longest_wk, 1), round(riv_longest_wk, 1), "mi"
                    else:
                        my_v, riv_v, u_s = my_week_miles, riv_week_miles, "mi"

                    with st.container(border=True):
                        c_top_l, c_top_r = st.columns([4, 1])
                        with c_top_l:
                            st.markdown(f"**{ch_ti}** ({ch_ty} • Goal: `{tg} {u_s}`)")
                        with c_top_r:
                            if st.button("Delete", key=f"del_ch_{ch_id}", use_container_width=True):
                                cur.execute("DELETE FROM rival_challenges WHERE id = ?", (ch_id,))
                                conn.commit()
                                safe_sync(conn)
                                st.rerun()

                        st.caption(f"You: **{my_v} / {tg} {u_s}**")
                        st.progress(min(my_v / max(tg, 0.1), 1.0))
                        st.caption(f"{primary_rival}: **{riv_v} / {tg} {u_s}**")
                        st.progress(min(riv_v / max(tg, 0.1), 1.0))
            else:
                st.caption("No custom challenges active this week—launch one above!")

        # --- ARENA SUBTAB 4: RIVAL RUNS & TRASH-TALK THREAD ---
        with arena_feed:
            rf_left, rf_right = st.columns([1.15, 1.0])
            with rf_left:
                st.markdown(f"#### {primary_rival}'s Recent Runs")
                cur.execute(
                    "SELECT id, run_date, miles, minutes, notes, COALESCE(surface, 'Road') "
                    "FROM runs WHERE username = ? ORDER BY run_date DESC, id DESC LIMIT 8",
                    (primary_rival,),
                )
                riv_recent = cur.fetchall()
                if riv_recent:
                    for rr_id, rr_dt, rr_mi, rr_min, rr_nt, rr_sf in riv_recent:
                        rr_pace = format_seconds_to_pace((float(rr_min) * 60.0) / max(float(rr_mi), 0.01))
                        with st.container(border=True):
                            st.markdown(f"**{rr_dt}** • `{rr_mi} mi` in `{rr_min} min` (`{rr_pace}/mi` • {rr_sf})")
                            if rr_nt:
                                st.write(rr_nt)
                            if st.button("Give Kudos", key=f"riv_kudos_{rr_id}"):
                                cur.execute("INSERT OR IGNORE INTO kudos (run_id, giver) VALUES (?, ?)", (rr_id, username))
                                conn.commit()
                                safe_sync(conn)
                                st.success("Kudos sent!")
                else:
                    st.caption(f"{primary_rival} hasn't logged any runs yet—send a nudge to get them started!")

            with rf_right:
                st.markdown("#### Head-to-Head Trash-Talk Thread")
                with st.form("arena_thread_form", clear_on_submit=True):
                    t_msg = st.text_input("Send Message / Nudge", placeholder=f"Talk trash or set a pace target for {primary_rival}...")
                    if st.form_submit_button("Post to Thread", type="primary", use_container_width=True) and t_msg.strip():
                        cur.execute(
                            "INSERT INTO nudges (sender, receiver, message, created_at) VALUES (?, ?, ?, ?)",
                            (username, primary_rival, t_msg.strip(), get_local_now().strftime("%b %d %I:%M%p")),
                        )
                        conn.commit()
                        safe_sync(conn)
                        st.rerun()

                cur.execute(
                    "SELECT sender, message, created_at FROM nudges "
                    "WHERE (sender = ? AND receiver = ?) OR (sender = ? AND receiver = ?) "
                    "ORDER BY id DESC LIMIT 15",
                    (username, primary_rival, primary_rival, username),
                )
                thread_rows = cur.fetchall()
                if thread_rows:
                    for snd, msg_b, ts_b in thread_rows:
                        with st.container(border=True):
                            st.markdown(f"**{snd}** • `{ts_b}`")
                            st.write(msg_b)
                else:
                    st.caption("No messages yet—drop the first challenge above!")

        st.divider()

    # ---------------------------------------------------------
    # Find & Add New Rivals (Always Available Below Arena)
    # ---------------------------------------------------------
    with st.expander("Find or Switch Rivals (Athletic.net & Community)", expanded=not bool(primary_rival)):
        r_mode = st.radio(
            "Search Method",
            ["Match by PR", "Search Name / School"],
            horizontal=True,
            key="logged_rival_mode",
        )

        if r_mode == "Match by PR":
            rc0, rc1, rc2, rc3 = st.columns([1.2, 0.8, 1.1, 1.1])
            with rc0:
                r_city = st.text_input("City (optional)", placeholder="Ramona", key="logged_r_city")
            with rc1:
                r_gen = st.selectbox("Division", ["M", "F"], key="logged_r_gen")
            with rc2:
                r_ev = st.selectbox("Event", STANDARD_EVENTS, index=5, key="logged_r_ev")
            with rc3:
                saved_mark = my_all_prs.get(r_ev) or DEFAULT_EVENT_MARKS.get(r_ev, "4:55")
                r_pr = st.text_input("Your PR", value=saved_mark, key="logged_r_pr")

            r_custom_name = ""
            if r_ev == "Custom":
                r_custom_name = st.text_input("Event Name", value=pr_custom_event or "3200m", key="logged_r_custom_ev")

            if st.button("Find Closest Rival", type="primary"):
                with st.spinner("Searching..."):
                    hits = search_athletic_net_section_rivals(
                        user_city=r_city,
                        event_short=r_ev,
                        user_pr_str=r_pr,
                        gender=r_gen,
                        custom_event_label=r_custom_name,
                    )
                if hits:
                    for h in hits:
                        persist_real_athletic_net_rival(conn, cur, h, hash_password, safe_sync)
                    st.session_state["logged_rival_hits"] = hits
                else:
                    st.warning("No match found. Try searching by name or school.")
        else:
            mc1, mc2, mc3 = st.columns([2, 0.8, 1])
            with mc1:
                q_name = st.text_input("Name or School", placeholder="Grant Beasley, Poway...", key="logged_q_name")
            with mc2:
                q_gen = st.selectbox("Division", ["M", "F"], key="logged_q_gen")
            with mc3:
                st.write("")
                st.write("")
                if st.button("Search", type="primary", use_container_width=True, key="logged_name_search_btn"):
                    cur.execute(
                        "SELECT username, team, pr_1600, pr_5k FROM users WHERE COALESCE(is_ai_rival, 0) = 0 AND username != ? AND (username LIKE ? OR team LIKE ?) LIMIT 10",
                        (username, f"%{q_name.strip()}%", f"%{q_name.strip()}%"),
                    )
                    loc_hits = [
                        {
                            "username": r[0],
                            "team": r[1] or "Member",
                            "school": r[1] or "Running Rivals",
                            "section": "Community",
                            "event": "1600m / 5K",
                            "time": r[2] or r[3] or "Active",
                            "diff": 0.0,
                            "profile_url": SITE_URL,
                        }
                        for r in cur.fetchall()
                    ]
                    net_hits = search_athletic_net_by_name_or_school(q_name, gender=q_gen)
                    for nh in net_hits:
                        persist_real_athletic_net_rival(conn, cur, nh, hash_password, safe_sync)
                    st.session_state["logged_rival_hits"] = loc_hits + net_hits

        if st.session_state.get("logged_rival_hits"):
            hits_list = st.session_state["logged_rival_hits"]
            hit_opts = [f"{h['username']} ({h['school']} • {h['event']}: {h['time']})" for h in hits_list]
            pick_i = st.selectbox("Matches", range(len(hit_opts)), format_func=lambda i: hit_opts[i], key="logged_pick_hit")
            chosen_rival = hits_list[pick_i]["username"]
            if st.button(f"Lock In {chosen_rival} as Active Rival", type="primary"):
                if chosen_rival not in rivals_list:
                    rivals_list.append(chosen_rival)
                cur.execute(
                    "UPDATE users SET rival = ?, rivals_list = ? WHERE username = ?",
                    (chosen_rival, json.dumps(rivals_list), username),
                )
                conn.commit()
                auto_sync_athlete_prs(
                    conn,
                    cur,
                    chosen_rival,
                    school_hint=hits_list[pick_i].get("school", ""),
                    force=False,
                    respect_manual_lock=True,
                )
                safe_sync(conn)
                st.success(f"{chosen_rival} is now your active rival!")
                st.rerun()


# =========================================================
# TAB 3: FEED & TEAM
# =========================================================
with tab_feed:
    f_left, f_right = st.columns([1.25, 1])

    with f_left:
        st.subheader("Activity Feed")
        cur.execute("""
            SELECT r.id, r.username, u.team, r.run_date, r.miles, r.minutes, r.notes,
                   COALESCE(r.surface, 'Road'), COALESCE(r.photo_b64, '')
            FROM runs r
            JOIN users u ON r.username = u.username
            WHERE COALESCE(r.is_public, 1) = 1
            ORDER BY r.run_date DESC, r.id DESC
            LIMIT 12
        """)
        feed_rows = cur.fetchall()
        if feed_rows:
            for r_id, f_user, f_team, f_dt, f_mi, f_min, f_note, f_surf, f_photo in feed_rows:
                pace_s = format_seconds_to_pace((float(f_min) * 60.0) / max(float(f_mi), 0.01))
                cur.execute("SELECT COUNT(*) FROM kudos WHERE run_id = ?", (r_id,))
                k_cnt = cur.fetchone()[0]

                with st.container(border=True):
                    st.markdown(f"**{f_user}** {f'({f_team})' if f_team else ''}  •  `{f_dt}`")
                    st.caption(f"{f_mi} mi in {f_min} min ({pace_s}/mi) • {f_surf}")
                    if f_note:
                        st.write(f_note)
                    if f_photo:
                        st.image(base64.b64decode(f_photo), use_container_width=True)

                    if st.button(f"Kudos ({k_cnt})", key=f"kudos_btn_{r_id}"):
                        cur.execute("INSERT OR IGNORE INTO kudos (run_id, giver) VALUES (?, ?)", (r_id, username))
                        conn.commit()
                        safe_sync(conn)
                        st.rerun()
        else:
            st.caption("No public runs yet.")

    with f_right:
        st.subheader("Leaderboard & Team")
        cur.execute("""
            SELECT u.username, u.team, COALESCE(SUM(r.miles), 0) as total_miles
            FROM users u
            LEFT JOIN runs r ON u.username = r.username
            WHERE COALESCE(u.is_ai_rival, 0) = 0
            GROUP BY u.username, u.team
            ORDER BY total_miles DESC
            LIMIT 10
        """)
        lb_rows = cur.fetchall()
        if lb_rows:
            df_lb = pd.DataFrame(lb_rows, columns=["Athlete", "Team", "Miles"])
            df_lb["Miles"] = df_lb["Miles"].round(1)
            st.dataframe(df_lb, use_container_width=True, hide_index=True)

        if team:
            st.markdown(f"**{team} Chat**")
            with st.form("team_chat_form", clear_on_submit=True):
                chat_msg = st.text_input("Message teammates", placeholder="Practice time, long run location...")
                if st.form_submit_button("Post", type="primary", use_container_width=True) and chat_msg.strip():
                    cur.execute(
                        "INSERT INTO team_chat (team, author, body, created_at) VALUES (?, ?, ?, ?)",
                        (team, username, chat_msg.strip(), get_local_now().strftime("%b %d %I:%M%p")),
                    )
                    conn.commit()
                    safe_sync(conn)
                    st.rerun()

            cur.execute("SELECT author, body, created_at FROM team_chat WHERE team = ? ORDER BY id DESC LIMIT 15", (team,))
            for c_au, c_bd, c_ts in cur.fetchall():
                with st.container(border=True):
                    st.markdown(f"**{c_au}** • `{c_ts}`")
                    st.write(c_bd)
        else:
            st.caption("Add your Team or School in **PRs & Gear** to unlock Team Chat.")


# =========================================================
# TAB 4: TOOLS & STANDARDS
# =========================================================
with tab_tools:
    ghost_map = {}
    if primary_rival:
        for ev_k, dist_m in [("800m", 800.0), ("1600m", 1600.0), ("3 Mile", 4828.03), ("5K", 5000.0)]:
            r_mark = riv_all_prs.get(ev_k, "")
            r_sec = parse_time_to_seconds(r_mark)
            if r_sec and r_sec > 0:
                lap_400 = (r_sec / dist_m) * 400.0
                ghost_map[f"{primary_rival} {ev_k} ({r_mark}) — {lap_400:.1f}s/400m"] = lap_400

    render_splits_and_vdot_tools(
        default_5k_pr=pr_5 if pr_5 else "18:30",
        target_weekly_miles=weekly_goal,
        rival_ghost_options=ghost_map,
    )

    with st.expander("Course Converter & College Recruiting Standards", expanded=False):
        t_course, t_rec = st.tabs(["Course Converter", "NCAA Standards"])
        with t_course:
            cc1, cc2, cc3 = st.columns([1.4, 1.4, 1])
            with cc1:
                course_a = st.selectbox("From Course", list(BUILTIN_COURSES.keys()), index=0)
            with cc2:
                course_b = st.selectbox("To Course", list(BUILTIN_COURSES.keys()), index=1)
            with cc3:
                c_time = st.text_input("Time", value="15:30")
            c_sec = parse_time_to_seconds(c_time)
            if c_sec:
                conv = convert_athletic_net_courses(course_a, course_b, c_time, c_sec)
                st.metric("Converted Time", format_seconds_to_pace(conv["converted_sec"], True))

        with t_rec:
            rc_div, rc_ev, rc_pr = st.columns(3)
            with rc_div:
                rec_div = st.selectbox("Division", ["Boys / Men", "Girls / Women"])
            with rc_ev:
                rec_ev = st.selectbox("Event", list(RECRUITING_STANDARDS["Boys / Men"].keys()), index=4)
            with rc_pr:
                rec_mark = st.text_input("Your PR", value=my_all_prs.get(rec_ev, "4:25"))
            rec_sec = parse_time_to_seconds(rec_mark)
            stds = RECRUITING_STANDARDS[rec_div][rec_ev]
            std_rows = []
            for tier_name, tier_sec in stds.items():
                gap_s = round(rec_sec - tier_sec, 2) if rec_sec else 0.0
                status = "Qualified" if (rec_sec and rec_sec <= tier_sec) else f"{gap_s:+.2f}s away"
                std_rows.append({"Level": tier_name, "Standard": format_seconds_to_pace(tier_sec, True), "Status": status})
            st.dataframe(pd.DataFrame(std_rows), use_container_width=True, hide_index=True)


# =========================================================
# TAB 5: PRS & GEAR
# =========================================================
with tab_profile:
    p_left, p_right = st.columns([1.3, 1])

    with p_left:
        st.subheader("Profile & Personal Records")

        ai_c1, ai_c2, ai_c3 = st.columns([1.8, 1.8, 1.3])
        with ai_c1:
            ai_lookup_name = st.text_input("Your Athletic.net Full Name", value=username, key="ai_self_name_in")
        with ai_c2:
            ai_lookup_school = st.text_input("School / Team", value=team, key="ai_self_school_in")
        with ai_c3:
            st.write("")
            st.write("")
            if st.button("AI Auto-Fill My PRs", use_container_width=True, key="ai_autofill_self_prs_btn"):
                with st.spinner("Searching Athletic.net for your verified PRs..."):
                    fetched_self = fetch_full_athlete_prs(ai_lookup_name, school_or_team=ai_lookup_school)
                if fetched_self.get("found") and fetched_self.get("prs"):
                    st.session_state["ai_prefill_prs"] = fetched_self["prs"]
                    if fetched_self.get("school") and not team:
                        st.session_state["ai_prefill_school"] = fetched_self["school"]
                    st.success(
                        f"Pre-filled {len(fetched_self['prs'])} PR(s) from Athletic.net! "
                        "Edit any time below and click Save Profile & PRs."
                    )
                else:
                    st.warning("No verified Athletic.net PRs found—enter or edit your marks manually below.")

        ai_pre = st.session_state.get("ai_prefill_prs", {})
        default_team_val = st.session_state.get("ai_prefill_school", team)

        with st.form("profile_prs_form"):
            pf1, pf2 = st.columns(2)
            with pf1:
                new_team = st.text_input("Team or School", value=default_team_val)
            with pf2:
                new_goal = st.number_input("Weekly Mileage Goal", min_value=5.0, max_value=150.0, value=weekly_goal, step=1.0)

            st.caption("All times are editable—tweak any auto-filled mark or type your own PRs:")
            e1, e2 = st.columns(2)
            with e1:
                in_100 = st.text_input("100m", value=ai_pre.get("100m") or pr_100)
                in_200 = st.text_input("200m", value=ai_pre.get("200m") or pr_200)
                in_400 = st.text_input("400m", value=ai_pre.get("400m") or pr_400)
                in_800 = st.text_input("800m", value=ai_pre.get("800m") or pr_800)
                in_1200 = st.text_input("1200m", value=ai_pre.get("1200m") or pr_1200)
            with e2:
                in_1600 = st.text_input("1600m", value=ai_pre.get("1600m") or pr_16)
                in_3mi = st.text_input("3 Mile", value=ai_pre.get("3 Mile") or pr_3mi)
                in_5k = st.text_input("5K", value=ai_pre.get("5K") or pr_5)
                in_half = st.text_input("Half Marathon", value=ai_pre.get("Half Marathon") or pr_half)
                in_mar = st.text_input("Marathon", value=ai_pre.get("Marathon") or pr_marathon)

            c_ev_col, c_tm_col = st.columns(2)
            with c_ev_col:
                in_cust_ev = st.text_input("Custom Event", value=pr_custom_event, placeholder="e.g., 3200m")
            with c_tm_col:
                in_cust_tm = st.text_input("Custom Time", value=pr_custom_time, placeholder="e.g., 9:58.4")

            if st.form_submit_button("Save Profile & PRs", type="primary", use_container_width=True):
                cur.execute(
                    "UPDATE users SET team = ?, weekly_goal = ?, pr_100 = ?, pr_200 = ?, pr_400 = ?, "
                    "pr_800 = ?, pr_1200 = ?, pr_1600 = ?, pr_3mi = ?, pr_5k = ?, pr_half = ?, "
                    "pr_marathon = ?, pr_custom_event = ?, pr_custom_time = ?, pr_locked = 1 WHERE username = ?",
                    (
                        new_team.strip(),
                        float(new_goal),
                        in_100.strip(),
                        in_200.strip(),
                        in_400.strip(),
                        in_800.strip(),
                        in_1200.strip(),
                        in_1600.strip(),
                        in_3mi.strip(),
                        in_5k.strip(),
                        in_half.strip(),
                        in_mar.strip(),
                        in_cust_ev.strip(),
                        in_cust_tm.strip(),
                        username,
                    ),
                )
                for ev_n, mk_s in [
                    ("1600m", in_1600.strip()),
                    ("3 Mile", in_3mi.strip()),
                    ("5K", in_5k.strip()),
                    ("800m", in_800.strip()),
                ]:
                    sec_v = parse_time_to_seconds(mk_s)
                    if sec_v and mk_s != my_all_prs.get(ev_n, ""):
                        cur.execute(
                            "INSERT INTO pr_history (username, event_name, mark_str, seconds, recorded_date) VALUES (?, ?, ?, ?, ?)",
                            (username, ev_n, mk_s, float(sec_v), str(today)),
                        )
                conn.commit()
                safe_sync(conn)
                st.session_state.pop("ai_prefill_prs", None)
                st.session_state.pop("ai_prefill_school", None)
                st.success("Saved!")
                st.rerun()

    with p_right:
        st.subheader("Shoe Rotation")
        with st.form("add_shoe_form", clear_on_submit=True):
            sh_name = st.text_input("Shoe Model", placeholder="e.g., Nike Pegasus 41")
            sh_init = st.number_input("Starting Miles", min_value=0.0, max_value=1000.0, value=0.0, step=5.0)
            if st.form_submit_button("Add Shoe", use_container_width=True) and sh_name.strip():
                cur.execute(
                    "INSERT INTO shoes (username, shoe_name, initial_miles) VALUES (?, ?, ?)",
                    (username, sh_name.strip(), float(sh_init)),
                )
                conn.commit()
                safe_sync(conn)
                st.rerun()

        cur.execute("SELECT shoe_name, initial_miles FROM shoes WHERE username = ?", (username,))
        shoes_rows = cur.fetchall()
        for s_nm, s_init in shoes_rows:
            logged_on_shoe = sum(float(r[2]) for r in my_runs if (r[5] or "") == s_nm)
            tot_s_mi = round(float(s_init) + logged_on_shoe, 1)
            st.write(f"**{s_nm}** — `{tot_s_mi} / 450 mi`")
            st.progress(min(tot_s_mi / 450.0, 1.0))

        cur.execute(
            "SELECT event_name, mark_str, seconds, recorded_date FROM pr_history WHERE username = ? ORDER BY recorded_date ASC, id ASC",
            (username,),
        )
        pr_hist_rows = cur.fetchall()
        if pr_hist_rows:
            with st.expander("PR Progression History & Chart", expanded=False):
                df_hist = pd.DataFrame(pr_hist_rows, columns=["Event", "Mark", "Seconds", "Date"])
                st.dataframe(df_hist[["Date", "Event", "Mark"]], use_container_width=True, hide_index=True)
                ev_hist_opts = sorted(df_hist["Event"].unique().tolist())
                sel_hist_ev = st.selectbox("Chart Event", ev_hist_opts, key="pr_hist_chart_ev")
                sub_h = df_hist[df_hist["Event"] == sel_hist_ev]
                if len(sub_h) >= 2:
                    st.line_chart(sub_h.set_index("Date")["Seconds"], use_container_width=True)

st.divider()
st.caption(f"Running Rivals • {SITE_DISPLAY}")
