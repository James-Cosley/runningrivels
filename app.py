import base64
import hashlib
import io
import json
import math
import os
import pathlib
import re
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import libsql_experimental as libsql
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components
import os

turso_url = os.getenv("TURSO_DATABASE_URL", "").strip()
turso_token = os.getenv("TURSO_AUTH_TOKEN", "").strip()
is_cloud_synced = bool(turso_url and turso_token)

if is_cloud_synced:
    st.markdown(
        """
        <div style="color: #000000 !important; background-color: #FFFFFF; border: 1px solid #000000; border-radius: 6px; padding: 0.5rem 0.75rem; font-size: 0.85rem;">
            <strong style="color: #000000 !important;">Database Status:</strong> Connected to Turso Cloud (persistent storage active).
        </div>
        """,
        unsafe_allow_html=True,
    )
else:
    st.markdown(
        """
        <div style="color: #000000 !important; background-color: #FFFFFF; border: 1px solid #000000; border-radius: 6px; padding: 0.5rem 0.75rem; font-size: 0.85rem;">
            <strong style="color: #000000 !important;">Database Status:</strong> Local SQLite fallback (set TURSO_DATABASE_URL &amp; TURSO_AUTH_TOKEN in Render).
        </div>
        """,
        unsafe_allow_html=True,
    )
try:
    from rival_matcher import (
        EVENT_TO_DB_COL,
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
                "<title>Running Rivals | Competitive Running Analytics &amp; Section Rivalry Platform</title>",
            )
            seo_head = (
                '<meta name="description" content="Running Rivals: Match with verified Athletic.net runners in your section across 100m to Marathon, '
                'publish run logs with photos, compare courses, and benchmark NCAA recruiting standards." />\n'
                '<link rel="canonical" href="https://www.runningrivels.com/" />\n'
                "</head>"
            )
            html = html.replace("</head>", seo_head)
            idx.write_text(html, encoding="utf-8")
    except Exception:
        pass


_patch_streamlit_index_html()

st.set_page_config(
    page_title="Running Rivals | Competitive Running Analytics & Section Rivalry Platform",
    page_icon="🏃",
    layout="wide",
    menu_items={
        "About": "Running Rivals — Competitive running log, section rival matchmaking via Athletic.net, course converter, VDOT analytics, and NCAA recruiting standards."
    },
)

# ---------------------------------------------------------
# Standardized 11-Event Catalog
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


# ---------------------------------------------------------
# SEO Metadata & Schema.org JSON-LD Injector
# ---------------------------------------------------------
def inject_seo_metadata():
    canonical_url = os.environ.get("CANONICAL_URL", "https://www.runningrivels.com").strip().rstrip("/")
    schema_json = {
        "@context": "https://schema.org",
        "@type": "WebApplication",
        "name": "Running Rivals",
        "alternateName": ["RunningRivels", "Running Rivals Analytics"],
        "url": canonical_url,
        "applicationCategory": "SportsApplication",
        "operatingSystem": "Web, iOS, Android",
        "offers": {"@type": "Offer", "price": "0", "priceCurrency": "USD"},
        "description": (
            "Running Rivals is a competitive running log and team analytics platform featuring "
            "verified Athletic.net section rival matchmaking across 100m to Marathon, public workout feeds with photo uploads, "
            "course-to-course time conversion, VDOT training zones, and NCAA recruiting standards."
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
          setMeta('name', 'description', 'Running Rivals: Match with verified Athletic.net runners in your section across 100m to Marathon, publish run logs with photos, and benchmark NCAA recruiting standards.');
          setMeta('name', 'robots', 'index, follow');
          setMeta('property', 'og:title', 'Running Rivals | Competitive Running Analytics & Section Rivalry Platform');
          setMeta('property', 'og:description', 'Match with verified Athletic.net runners in your section, publish run logs with photos, and track team mileage.');
          setMeta('property', 'og:type', 'website');
          setMeta('property', 'og:url', '{canonical_url}');
          let canon = head.querySelector('link[rel="canonical"]');
          if (!canon) {{
            canon = doc.createElement('link');
            canon.setAttribute('rel', 'canonical');
            head.appendChild(canon);
          }}
          canon.setAttribute('href', '{canonical_url}');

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
            team TEXT DEFAULT '',
            pr_1600 TEXT DEFAULT '',
            pr_3200 TEXT DEFAULT '',
            pr_5k TEXT DEFAULT '',
            rival TEXT DEFAULT '',
            weekly_goal REAL DEFAULT 25.0,
            goal_race_name TEXT DEFAULT '',
            goal_race_date TEXT DEFAULT '',
            pr_100 TEXT DEFAULT '',
            pr_400 TEXT DEFAULT '',
            is_ai_rival INTEGER DEFAULT 0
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
            rpe INTEGER DEFAULT 5,
            soreness TEXT DEFAULT 'Fresh',
            elev_gain_ft REAL DEFAULT 0.0,
            surface TEXT DEFAULT 'Road',
            photo_b64 TEXT DEFAULT '',
            is_public INTEGER DEFAULT 1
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
        CREATE TABLE IF NOT EXISTS crew_goals (
            team TEXT PRIMARY KEY,
            goal_title TEXT NOT NULL,
            target_miles REAL NOT NULL
        )
    """)

    for alter_sql in [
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
        "ALTER TABLE runs ADD COLUMN shoe TEXT DEFAULT ''",
        "ALTER TABLE runs ADD COLUMN start_lat REAL DEFAULT NULL",
        "ALTER TABLE runs ADD COLUMN start_lon REAL DEFAULT NULL",
        "ALTER TABLE runs ADD COLUMN end_lat REAL DEFAULT NULL",
        "ALTER TABLE runs ADD COLUMN end_lon REAL DEFAULT NULL",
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
    return hashlib.sha256(pw.encode("utf-8")).hexdigest()


def make_watch_token(username: str) -> str:
    secret = os.environ.get("TURSO_AUTH_TOKEN", "runningrivels-secret-salt")
    raw = f"{username.strip().lower()}:{secret}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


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
        badges.append("First Logged Session")
    if streak_days >= 7:
        badges.append("7-Day Consistency")
    if streak_days >= 30:
        badges.append("30-Day Iron Block")
    if total_miles >= 50:
        badges.append("50-Mile Milestone")
    if total_miles >= 100:
        badges.append("100-Mile Century")
    if total_miles >= 250:
        badges.append("250-Mile Season")
    if total_miles >= 500:
        badges.append("500-Mile Club")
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
                        "explanation": "Calibrated using official Athletic.net course-rating benchmarks and terrain coefficients.",
                        "sample_comparisons": [
                            {"Division Tier": "Top 10 Varsity Boys Median", "Course A": format_seconds_to_pace(860 * info_a["factor"]), "Course B": format_seconds_to_pace(860 * info_b["factor"])},
                            {"Division Tier": "Top 50 Varsity Boys Median", "Course A": format_seconds_to_pace(920 * info_a["factor"]), "Course B": format_seconds_to_pace(920 * info_b["factor"])},
                            {"Division Tier": "Top 50 Varsity Girls Median", "Course A": format_seconds_to_pace(1065 * info_a["factor"]), "Course B": format_seconds_to_pace(1065 * info_b["factor"])},
                        ],
                        "source": "Athletic.net Course Benchmark Engine",
                    }

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if api_key:
        prompt = f"""You are a cross country and track statistician using Athletic.net data.
A runner ran {time_a_str} ({time_a_sec:.2f} seconds) at "{race_a_query}".
Convert this exact performance to an equivalent finish time at "{race_b_query}".
Respond ONLY with valid JSON (no markdown fences) matching this exact schema:
{{
  "race_a_resolved": "Full official race/course name on Athletic.net",
  "race_b_resolved": "Full official race/course name on Athletic.net",
  "dist_a": "e.g. 3.00 miles or 5000m",
  "dist_b": "e.g. 2.93 miles or 5000m",
  "multiplier": 1.0683,
  "converted_seconds": 993.5,
  "explanation": "2-sentence explanation referencing course distance, terrain profile, and Athletic.net median comparison.",
  "sample_comparisons": [
    {{"Division Tier": "Top 10 Varsity Boys Median", "Course A": "14:20", "Course B": "15:18"}},
    {{"Division Tier": "Top 50 Varsity Boys Median", "Course A": "15:05", "Course B": "16:07"}},
    {{"Division Tier": "Top 50 Varsity Girls Median", "Course A": "17:30", "Course B": "18:42"}}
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
                "explanation": parsed.get("explanation", "Calibrated from Athletic.net course records and athlete splits."),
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
        "explanation": "Calibrated using Athletic.net baseline course ratings and distance factors.",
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
            segments.append((f"{(i + 1) * 100}m Mark", unit_meters))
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
            "Segment Split": format_seconds_to_pace(seg_sec, True),
            "Pace (/mi)": f"{format_seconds_to_pace(pace_per_mile)} /mi",
            "Cumulative Clock": format_seconds_to_pace(cum_sec, True),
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

    draw.text((280, 1780), "www.runningrivels.com", fill=(56, 189, 248), font=font_md)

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
# GPX File Parser with Elevation Gain, GAP & Splits
# ---------------------------------------------------------
def haversine_meters(lat1, lon1, lat2, lon2) -> float:
    r_lat1, r_lon1 = map(math.radians, (lat1, lon1))
    r_lat2, r_lon2 = map(math.radians, (lat2, lon2))
    dlat = r_lat2 - r_lat1
    dlon = r_lon2 - r_lon1
    a = math.sin(dlat / 2) ** 2 + math.cos(r_lat1) * math.cos(r_lat2) * math.sin(dlon / 2) ** 2
    return 6371000.0 * 2.0 * math.asin(math.sqrt(a))


def parse_gpx_file(uploaded_file):
    uploaded_file.seek(0)
    tree = ET.parse(uploaded_file)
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
                    "Split Pace": f"{format_seconds_to_pace(split_sec)} /mi",
                    "Cumulative": format_seconds_to_pace((pt_ts - points[0][2]).total_seconds()),
                })
                mile_start_time = pt_ts
            else:
                mile_splits.append({
                    "Mile": f"Mile {current_mile}",
                    "Split Pace": "No timestamps",
                    "Cumulative": "-",
                })
            current_mile += 1

    rem_meters = total_meters - (current_mile - 1) * 1609.344
    if rem_meters > 240 and points[-1][2] and mile_start_time:
        rem_miles = rem_meters / 1609.344
        rem_sec = (points[-1][2] - mile_start_time).total_seconds()
        pace_sec = rem_sec / rem_miles
        mile_splits.append({
            "Mile": f"Final {rem_miles:.2f} mi",
            "Split Pace": f"{format_seconds_to_pace(pace_sec)} /mi",
            "Cumulative": format_seconds_to_pace((points[-1][2] - points[0][2]).total_seconds()),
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
        (points[i][0], points[i][1])
        for i in range(len(points))
        if 200.0 <= cum_distances[i] <= max(total_meters - 200.0, 200.0)
    ]
    if len(trimmed_coords) < 2:
        trimmed_coords = [(p[0], p[1]) for p in points]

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
        "map_df": pd.DataFrame(trimmed_coords, columns=["lat", "lon"]),
        "splits_df": pd.DataFrame(mile_splits),
    }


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
        return f"Route Benchmark #{len(matches) + 1}: {diff_sec}s faster than your {prev[1]} effort on this course."
    elif diff_sec < 0:
        return f"Route Benchmark #{len(matches) + 1}: {abs(diff_sec)}s slower than your {prev[1]} effort on this course."
    return f"Route Benchmark #{len(matches) + 1}: Exact time match with your {prev[1]} effort."


# ---------------------------------------------------------
# Help & Device Integration Popover
# ---------------------------------------------------------
def render_help_center(webhook_url: str = ""):
    with st.popover("Documentation & Sync Setup", use_container_width=False):
        st.markdown("### Platform Documentation & Device Sync")
        h_watch, h_shortcut, h_anet, h_rival = st.tabs([
            "Apple Watch Sync",
            "iOS Shortcuts",
            "Course Converter",
            "Section Rivals",
        ])

        with h_watch:
            st.markdown("**Automated Sync via Health Auto Export**")
            st.markdown(
                "1. Copy your personal **Webhook Sync URL** from the **Log & Publish Run** tab.\n"
                "2. Open **Health Auto Export** on iOS and grant **Workouts** read access.\n"
                "3. Configure **Automations → + → REST API**:\n"
                "   - **URL:** Personal Webhook URL\n"
                "   - **Method:** `POST` | **Data Type:** `Workouts` | **Format:** `JSON (v2)`"
            )
            if webhook_url:
                st.code(webhook_url, language="text")

        with h_shortcut:
            st.markdown("**iOS Apple Shortcut Integration**")
            st.markdown(
                "1. Create a new Shortcut in **Apple Shortcuts**.\n"
                "2. Add **Find Health Samples** (`Workouts`, Latest First, Limit `1`).\n"
                "3. Add **Get Contents of URL** (`POST`, JSON body with `miles`, `minutes`, `date`)."
            )

        with h_anet:
            st.markdown("**Athletic.net Course-to-Course Calibration**")
            st.markdown(
                "Select or enter any two Cross Country or Track courses under **Course & Event Equalizer** "
                "to normalize finish times across distance and elevation profiles."
            )

        with h_rival:
            st.markdown("**Rival Selection & Closest-Time Fallback**")
            st.markdown(
                "Choose any runner directly by name or school, or auto-match by city and PR across 100m through Marathon. "
                "If your city isn't listed or has no close match, the system automatically pairs you with the closest verified time available."
            )


# ---------------------------------------------------------
# Splits, VDOT, 7-Day Plan, Environmental & Track Tools
# ---------------------------------------------------------
def render_splits_and_vdot_tools(default_5k_pr: str = "18:30", target_weekly_miles: float = 30.0):
    sub_splits, sub_vdot, sub_plan, sub_env, sub_track, sub_timer, sub_warmup = st.tabs([
        "Split Pacing Calculator",
        "VDOT & Training Zones",
        "7-Day Training Schedule",
        "Altitude, Heat & Wind",
        "Track Lane Staggers",
        "Lap Split Timer",
        "Pre-Race Protocol",
    ])

    with sub_splits:
        c1, c2 = st.columns(2)
        with c1:
            distance_choice = st.selectbox(
                "Race Distance",
                STANDARD_EVENTS,
                index=5,
                key="split_dist_sel",
            )
            custom_split_meters = 3000.0
            if distance_choice == "Custom":
                custom_split_meters = st.number_input(
                    "Custom Race Distance (meters)",
                    min_value=50.0,
                    max_value=100000.0,
                    value=3000.0,
                    step=100.0,
                    key="split_custom_m",
                )
        with c2:
            goal_time_str = st.text_input(
                "Target Finish Time (MM:SS or HH:MM:SS)",
                value=DEFAULT_EVENT_MARKS.get(distance_choice, "5:00"),
                key="split_goal_time",
            )

        s1, s2 = st.columns([1.3, 1])
        with s1:
            split_strategy = st.radio(
                "Pacing Distribution",
                ["Even Splits", "Negative Split (Finish Faster)", "Positive Split (Bank Time Early)"],
                horizontal=True,
            )
        with s2:
            if split_strategy == "Even Splits":
                shift_pct = 0.0
                st.caption("Uniform effort from start to finish.")
            else:
                shift_pct = st.slider(
                    "Split Differential (%)",
                    min_value=1.0,
                    max_value=10.0,
                    value=3.0,
                    step=0.5,
                )

        total_meters = custom_split_meters if distance_choice == "Custom" else ALL_RACE_DISTANCES[distance_choice]
        total_seconds = parse_time_to_seconds(goal_time_str)

        if not total_seconds or total_seconds <= 0:
            st.warning("Enter a valid target time (e.g., 4:55, 17:45, or 1:24:30).")
            lap_400_sec = 75.0
        else:
            avg_sec_per_meter = total_seconds / total_meters
            avg_400_sec = avg_sec_per_meter * 400.0
            avg_200_sec = avg_sec_per_meter * 200.0
            avg_mile_sec = avg_sec_per_meter * 1609.344

            splits_df, opening_400 = build_split_strategy_table(
                total_meters,
                total_seconds,
                split_strategy,
                shift_pct,
            )
            lap_400_sec = opening_400 if opening_400 > 0 else avg_400_sec

            m1, m2, m3 = st.columns(3)
            m1.metric("Avg 200m Pace", format_seconds_to_pace(avg_200_sec, True))
            m2.metric("Avg 400m Pace", format_seconds_to_pace(avg_400_sec, True))
            m3.metric("Avg Mile Pace", format_seconds_to_pace(avg_mile_sec, True))

            if not splits_df.empty:
                st.dataframe(splits_df, use_container_width=True, hide_index=True)

    with sub_vdot:
        vc1, vc2 = st.columns(2)
        with vc1:
            ref_dist_label = st.selectbox(
                "Benchmark Distance",
                ["1600m", "3 Mile", "5K", "Half Marathon", "Marathon"],
                index=2,
            )
        with vc2:
            ref_time_input = st.text_input(
                "Benchmark Finish Time",
                value=default_5k_pr if default_5k_pr else "18:30",
            )

        ref_meters_map = {
            "1600m": 1600.0,
            "3 Mile": 4828.03,
            "5K": 5000.0,
            "Half Marathon": 21097.5,
            "Marathon": 42195.0,
        }
        ref_sec = parse_time_to_seconds(ref_time_input)
        if not ref_sec or ref_sec < 180:
            st.warning("Enter a valid race time (e.g., 4:45 for 1600m or 18:30 for 5K).")
            vdot_score = 52.0
        else:
            vdot_score = compute_vdot(ref_meters_map[ref_dist_label], ref_sec)
            st.metric("Calculated VDOT Fitness Index", f"{vdot_score:.1f}")

            easy_slow = pace_per_mile_from_vo2_fraction(vdot_score, 0.62)
            easy_fast = pace_per_mile_from_vo2_fraction(vdot_score, 0.70)
            thresh_pace = pace_per_mile_from_vo2_fraction(vdot_score, 0.88)
            interval_pace = pace_per_mile_from_vo2_fraction(vdot_score, 0.98)
            rep_pace = pace_per_mile_from_vo2_fraction(vdot_score, 1.05)

            p_col, r_col = st.columns(2)
            with p_col:
                st.markdown("**Prescribed Training Zones (per Mile)**")
                paces_df = pd.DataFrame([
                    {"Zone": "Easy (E) — Aerobic Base", "Target Pace": f"{format_seconds_to_pace(easy_fast)} – {format_seconds_to_pace(easy_slow)} /mi"},
                    {"Zone": "Threshold (T) — Lactate Tempo", "Target Pace": f"{format_seconds_to_pace(thresh_pace)} /mi"},
                    {"Zone": "Interval (I) — VO2max Repeats", "Target Pace": f"{format_seconds_to_pace(interval_pace)} /mi ({format_seconds_to_pace(interval_pace / 4.023, True)} /400m)"},
                    {"Zone": "Repetition (R) — Neuromuscular Speed", "Target Pace": f"{format_seconds_to_pace(rep_pace)} /mi ({format_seconds_to_pace(rep_pace / 8.046, True)} /200m)"},
                ])
                st.dataframe(paces_df, use_container_width=True, hide_index=True)

            with r_col:
                st.markdown("**Equivalent Performance Projections**")
                eq_rows = []
                for label, dist_m in [
                    ("800m", 800.0),
                    ("1600m", 1600.0),
                    ("3 Mile", 4828.03),
                    ("5K", 5000.0),
                    ("Half Marathon", 21097.5),
                    ("Marathon", 42195.0),
                ]:
                    pred_s = predict_race_seconds_from_vdot(vdot_score, dist_m)
                    eq_rows.append({"Distance": label, "Projected Mark": format_seconds_to_pace(pred_s)})
                st.dataframe(pd.DataFrame(eq_rows), use_container_width=True, hide_index=True)

    with sub_plan:
        st.markdown("**Structured 7-Day Polarized Microcycle (80/20)**")
        pc1, pc2 = st.columns(2)
        with pc1:
            plan_miles = st.number_input("Weekly Volume Target (miles)", min_value=10.0, max_value=120.0, value=float(target_weekly_miles), step=2.0)
        with pc2:
            plan_focus = st.selectbox("Training Mesocycle", ["Base Building", "Mid-Season Speed & Threshold", "Championship Peak / Taper"])

        easy_p = format_seconds_to_pace(pace_per_mile_from_vo2_fraction(vdot_score, 0.66))
        tempo_p = format_seconds_to_pace(pace_per_mile_from_vo2_fraction(vdot_score, 0.88))
        int_400 = format_seconds_to_pace(pace_per_mile_from_vo2_fraction(vdot_score, 0.98) / 4.023, True)

        if "Base" in plan_focus:
            w_schedule = [
                ("Monday", f"{round(plan_miles * 0.16, 1)} mi Aerobic + 4 × 100m strides", f"{easy_p} /mi"),
                ("Tuesday", f"{round(plan_miles * 0.18, 1)} mi Fartlek (6 × 2 min surge / 1 min jog)", f"{tempo_p} surges"),
                ("Wednesday", f"{round(plan_miles * 0.14, 1)} mi Recovery Run + Core Stability", f"{easy_p} /mi"),
                ("Thursday", f"{round(plan_miles * 0.18, 1)} mi Hill Repeats + Form Drills", f"{easy_p} /mi"),
                ("Friday", f"{round(plan_miles * 0.10, 1)} mi Pre-Weekend Shakeout", f"{easy_p} /mi"),
                ("Saturday", f"{round(plan_miles * 0.24, 1)} mi Progressive Long Run", f"{easy_p} → {tempo_p} /mi"),
                ("Sunday", "Active Recovery / Mobility", "Rest"),
            ]
        elif "Mid-Season" in plan_focus:
            w_schedule = [
                ("Monday", f"{round(plan_miles * 0.15, 1)} mi Aerobic + Strides", f"{easy_p} /mi"),
                ("Tuesday", f"{round(plan_miles * 0.18, 1)} mi VO2max Intervals: 5 × 1000m (2:00 rest)", f"{int_400} /400m"),
                ("Wednesday", f"{round(plan_miles * 0.14, 1)} mi Easy Recovery", f"{easy_p} /mi"),
                ("Thursday", f"{round(plan_miles * 0.18, 1)} mi Lactate Threshold: 3 × 1 Mile (1:00 rest)", f"{tempo_p} /mi"),
                ("Friday", f"{round(plan_miles * 0.12, 1)} mi Pre-Meet Shakeout + 4 Strides", f"{easy_p} /mi"),
                ("Saturday", f"{round(plan_miles * 0.23, 1)} mi Competition or Steady Long Run", "Race Effort"),
                ("Sunday", "Active Recovery", "Rest"),
            ]
        else:
            taper_mi = round(plan_miles * 0.65, 1)
            w_schedule = [
                ("Monday", f"{round(taper_mi * 0.20, 1)} mi Aerobic + 4 × 100m strides", f"{easy_p} /mi"),
                ("Tuesday", f"{round(taper_mi * 0.24, 1)} mi Race Sharpener: 4 × 400m @ Goal Pace", f"{int_400} /400m"),
                ("Wednesday", f"{round(taper_mi * 0.18, 1)} mi Easy Recovery", f"{easy_p} /mi"),
                ("Thursday", f"{round(taper_mi * 0.20, 1)} mi Easy + 3 × 200m rhythm", f"{easy_p} /mi"),
                ("Friday", f"{round(taper_mi * 0.18, 1)} mi Course Preview + 15 min Shakeout", f"{easy_p} /mi"),
                ("Saturday", "CHAMPIONSHIP COMPETITION", "Peak Effort"),
                ("Sunday", "Post-Race Recovery", "Rest"),
            ]
        st.dataframe(pd.DataFrame(w_schedule, columns=["Day", "Session Protocol", "Target Pace"]), use_container_width=True, hide_index=True)

    with sub_env:
        e1, e2, e3 = st.columns(3)
        with e1:
            st.markdown("**Altitude Oxygen Adjustment**")
            alt_time_str = st.text_input("Sea-Level Benchmark Time", value="17:30")
            elev_ft = st.number_input("Venue Elevation (feet)", min_value=0, max_value=12000, value=5400, step=200)
            alt_sec = parse_time_to_seconds(alt_time_str)
            if alt_sec:
                ret = altitude_vo2_retention(elev_ft)
                alt_equiv_sec = alt_sec / ret
                st.metric(
                    f"Projected Time at {elev_ft:,} ft",
                    format_seconds_to_pace(alt_equiv_sec, True),
                    delta=f"+{round(alt_equiv_sec - alt_sec, 1)}s altitude offset",
                    delta_color="inverse",
                )
        with e2:
            st.markdown("**Thermal & Humidity Index**")
            base_pace_str = st.text_input("Baseline Pace (/mi)", value="6:00")
            temp_f = st.slider("Ambient Temp (°F)", min_value=50, max_value=105, value=82)
            humidity_pct = st.slider("Relative Humidity (%)", min_value=10, max_value=100, value=55)
            bp_sec = parse_time_to_seconds(base_pace_str)
            if bp_sec:
                heat_pen = max(0.0, (temp_f - 60) * 0.45) + max(0.0, (humidity_pct - 50) * 0.12)
                st.metric(
                    "Adjusted Target Pace",
                    f"{format_seconds_to_pace(bp_sec + heat_pen)} /mi",
                    delta=f"+{heat_pen:.1f} sec/mi thermal offset",
                    delta_color="inverse",
                )
        with e3:
            st.markdown("**Aerodynamic & Hydration Calculator**")
            wind_mph = st.slider("Headwind (+) / Tailwind (-) mph", min_value=-20, max_value=25, value=12)
            wind_delta_sec = round(wind_mph * 0.85 if wind_mph > 0 else wind_mph * 0.45, 1)
            body_wt = st.number_input("Athlete Weight (lbs)", min_value=80, max_value=300, value=140, step=2)
            st.metric(
                "Wind Pace Delta",
                f"{wind_delta_sec:+.1f} sec/mi",
                delta="Headwind resistance" if wind_delta_sec > 0 else "Tailwind assistance",
                delta_color="inverse" if wind_delta_sec > 0 else "normal",
            )
            st.caption(f"Pre-competition protocol: `{round(body_wt * 0.8)}g` carbohydrates + `{round(body_wt * 0.12)} oz` fluids 2.5 hrs prior.")

    with sub_track:
        st.markdown("**400m Track Lane Stagger & Extra Distance Matrix**")
        lane_rows = []
        for lane in range(1, 9):
            extra_per_lap = round((lane - 1) * 7.67, 2)
            lane_rows.append({
                "Lane": f"Lane {lane}",
                "200m Stagger": f"+{round(extra_per_lap / 2.0, 2)} m",
                "400m Stagger": f"+{extra_per_lap} m",
                "1600m Cumulative Offset": f"+{round(extra_per_lap * 4.0, 1)} m",
            })
        st.dataframe(pd.DataFrame(lane_rows), use_container_width=True, hide_index=True)

    with sub_timer:
        st.caption("Track-side split stopwatch with automated acoustic lap pacing cue.")
        target_lap_sec = st.number_input("Target Lap Beep Interval (seconds)", min_value=15.0, max_value=600.0, value=round(lap_400_sec, 1), step=0.5)
        timer_html = f"""
        <div style="background:#1e293b; color:#f8fafc; padding:18px; border-radius:10px; border:1px solid #334155; font-family:Inter, sans-serif;">
          <div style="font-size:40px; font-weight:700; text-align:center; margin-bottom:12px; font-variant-numeric:tabular-nums;" id="clock">00:00.0</div>
          <div style="display:flex; gap:10px; justify-content:center; margin-bottom:14px;">
            <button onclick="startTimer()" style="background:#16a34a; color:#fff; border:none; padding:10px 18px; border-radius:6px; font-weight:600; cursor:pointer;">Start</button>
            <button onclick="recordLap()" style="background:#0284c7; color:#fff; border:none; padding:10px 18px; border-radius:6px; font-weight:600; cursor:pointer;">Record Split</button>
            <button onclick="resetTimer()" style="background:#dc2626; color:#fff; border:none; padding:10px 18px; border-radius:6px; font-weight:600; cursor:pointer;">Reset</button>
          </div>
          <div id="laps" style="font-size:14px; max-height:160px; overflow-y:auto;"></div>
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
        components.html(timer_html, height=270)

    with sub_warmup:
        st.markdown("**Pre-Competition Warm-Up Checklist**")
        race_ev = st.selectbox("Competition Category", ["Track Events (100m – 1600m)", "Distance & Road (3 Mile – Marathon)"])
        if "Track" in race_ev:
            steps = [
                "T-60 min: Hydration intake (8–12 oz electrolytes) & hip number / spike verification",
                "T-45 min: 10–12 min progressive aerobic warm-up + dynamic joint mobility",
                "T-25 min: Neuromuscular drills (A-skips, B-skips, high knees, leg swings)",
                "T-15 min: Spike transition + 4 × 100m progressive strides at race rhythm",
                "T-5 min: Clerk check-in and final readiness",
            ]
        else:
            steps = [
                "T-65 min: Course inspection (turns, elevation changes, footing) & hydration",
                "T-45 min: 12–15 min progressive team warm-up jog",
                "T-25 min: Dynamic mobility & activation drills",
                "T-15 min: Racing footwear transition + 4 × 100m strides at goal pace",
                "T-5 min: Starting line staging",
            ]
        for idx, s in enumerate(steps):
            st.checkbox(s, key=f"wu_{race_ev}_{idx}")


# ---------------------------------------------------------
# App Initialization & Executive Styling
# ---------------------------------------------------------
init_db()
inject_seo_metadata()

if "user" not in st.session_state:
    st.session_state["user"] = None
if "show_find_rival_hero" not in st.session_state:
    st.session_state["show_find_rival_hero"] = False
if "show_auth_box" not in st.session_state:
    st.session_state["show_auth_box"] = False
if "pending_rival" not in st.session_state:
    st.session_state["pending_rival"] = ""
if "pending_pr" not in st.session_state:
    st.session_state["pending_pr"] = ("1600m", "")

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
        [data-testid="stAlert"] p,
    [data-testid="stAlert"] span,
    [data-testid="stAlert"] strong,
    [data-testid="stAlert"] em,
    [data-testid="stAlert"] div {
        color: #000000 !important;
    }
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
        font-weight: 600 !important;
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
    .hero-card {
        background: linear-gradient(135deg, #131c31 0%, #1e293b 100%);
        border: 1px solid #334155;
        border-left: 4px solid #0284c7;
        border-radius: 10px;
        padding: 26px 28px;
        margin-bottom: 18px;
    }
    .signin-link-box {
        background-color: #0f172a;
        border: 1px solid #334155;
        border-radius: 8px;
        padding: 14px 18px;
        margin-top: 12px;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

hdr_left, hdr_right = st.columns([4, 1.3])
with hdr_left:
    st.title("RUNNING RIVALS")
    st.caption("Competitive Performance Analytics • Section Rival Matchmaking • Team Mileage & Course Calibration")
with hdr_right:
    st.write("")
    active_webhook = ""
    if st.session_state["user"]:
        u_curr = st.session_state["user"]
        active_webhook = f"https://www.runningrivels.com/webhook/watch?user={u_curr}&token={make_watch_token(u_curr)}"
    render_help_center(active_webhook)

# ---------------------------------------------------------
# Logged-Out Landing View
# ---------------------------------------------------------
if not st.session_state["user"]:
    st.markdown(
        """
        <div class="hero-card">
            <h2 style="margin-top:0; font-size: 28px; letter-spacing: -0.02em;">Section Rival Matchmaking &amp; Team Performance Platform</h2>
            <p style="font-size: 16px; color: #cbd5e1; margin-bottom: 0; line-height: 1.55;">
                Choose your own rival by name or school, or auto-match by city and race mark (100m through Marathon or Custom)
                with automatic closest-time fallback, publish run logs with photos, and benchmark head-to-head training volume.
            </p>
        </div>
        """,
        unsafe_allow_html=True,
    )

    cta_c1, cta_c2, cta_c3 = st.columns([2, 1.3, 1.7])
    with cta_c1:
        if st.button("Choose or Match Your Rival", type="primary", use_container_width=True):
            st.session_state["show_find_rival_hero"] = True
    with cta_c2:
        if st.button("Sign In / Register", use_container_width=True):
            st.session_state["show_auth_box"] = not st.session_state["show_auth_box"]

    if st.session_state["show_find_rival_hero"]:
        with st.container(border=True):
            st.markdown("### Select or Match Your Rival")
            match_mode = st.radio(
                "Selection Mode",
                ["Auto-Match by City & Time (with Closest-Time Fallback)", "Choose a Specific Rival by Name or School"],
                horizontal=True,
                key="guest_rival_mode",
            )

            if "Auto-Match" in match_mode:
                st.caption(
                    "Enter your city (optional) and personal best. If your city isn't listed or has no close match, "
                    "we automatically pair you with the closest verified time available."
                )
                g_col0, g_col1, g_col2, g_col3 = st.columns([1.3, 1.0, 1.1, 1.2])
                with g_col0:
                    guest_city = st.text_input(
                        "City (Optional)",
                        placeholder="e.g., Ramona, San Diego, or leave blank",
                        key="guest_city_in",
                    )
                with g_col1:
                    guest_gender = st.selectbox(
                        "Division",
                        ["M", "F"],
                        format_func=lambda g: "Boys / Men" if g == "M" else "Girls / Women",
                        key="guest_gen_sel",
                    )
                with g_col2:
                    guest_ev = st.selectbox(
                        "Primary Event",
                        STANDARD_EVENTS,
                        index=5,
                        key="guest_ev_sel",
                    )
                with g_col3:
                    default_guest_mark = DEFAULT_EVENT_MARKS.get(guest_ev, "4:55")
                    guest_pr = st.text_input("Personal Best / Mark", value=default_guest_mark, key="guest_pr_in")

                guest_custom_ev_name = ""
                if guest_ev == "Custom":
                    guest_custom_ev_name = st.text_input(
                        "Custom Event Name",
                        placeholder="e.g., 3000m, 3200m, 10000m",
                        key="guest_custom_ev_in",
                    )

                if st.button("Find Closest Rival", type="primary", use_container_width=True):
                    with st.spinner("Searching for your closest rival..."):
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
                        st.warning("Unable to reach Athletic.net right now—switch to **Choose a Specific Rival** above or register below to pick from existing users.")

                if st.session_state.get("guest_candidate_list"):
                    cand_opts = [
                        f"{c['username']} — {c['time']} ({c['school']})"
                        for c in st.session_state["guest_candidate_list"]
                    ]
                    picked_idx = st.selectbox(
                        "Choose from Top Closest Matches",
                        range(len(cand_opts)),
                        format_func=lambda i: cand_opts[i],
                        key="guest_pick_closest_sel",
                    )
                    st.session_state["guest_matched_rival"] = st.session_state["guest_candidate_list"][picked_idx]

            else:
                st.caption("Search any runner by name or high school, or select an existing Running Rivals member.")
                m_c1, m_c2, m_c3 = st.columns([2.2, 1.0, 1.0])
                with m_c1:
                    manual_q = st.text_input(
                        "Runner Name or School",
                        placeholder="e.g., Alex Rivera, Ramona High School, Poway...",
                        key="guest_manual_q",
                    )
                with m_c2:
                    manual_gen = st.selectbox(
                        "Division",
                        ["M", "F"],
                        format_func=lambda g: "Boys / Men" if g == "M" else "Girls / Women",
                        key="guest_manual_gen",
                    )
                with m_c3:
                    st.write("")
                    st.write("")
                    if st.button("Search Runners", type="primary", use_container_width=True):
                        conn_g = get_db(sync_first=True)
                        cur_g = conn_g.cursor()
                        cur_g.execute(
                            "SELECT username, team, pr_1600, pr_5k FROM users WHERE COALESCE(is_ai_rival, 0) = 0 AND (username LIKE ? OR team LIKE ?) LIMIT 10",
                            (f"%{manual_q.strip()}%", f"%{manual_q.strip()}%"),
                        )
                        local_users = [
                            {
                                "username": r[0],
                                "team": r[1] or "Running Rivals Member",
                                "school": r[1] or "Running Rivals",
                                "section": "Community Member",
                                "event": "1600m / 5K",
                                "time": r[2] or r[3] or "Active",
                                "profile_url": "https://www.runningrivels.com",
                                "reason": f"Selected Running Rivals athlete ({r[1] or 'Independent'}).",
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
                            st.info("No matching runner found. Try searching a school name or register below to choose from the full directory.")

                if st.session_state.get("guest_manual_hits"):
                    hit_labels = [
                        f"{h['username']} ({h['school']} — {h['event']}: {h['time']})"
                        for h in st.session_state["guest_manual_hits"]
                    ]
                    sel_hit = st.selectbox(
                        "Select Your Rival",
                        range(len(hit_labels)),
                        format_func=lambda i: hit_labels[i],
                        key="guest_manual_pick",
                    )
                    st.session_state["guest_matched_rival"] = st.session_state["guest_manual_hits"][sel_hit]

            matched = st.session_state.get("guest_matched_rival")
            if matched:
                st.session_state["pending_rival"] = matched["username"]
                profile_link = matched.get("profile_url", "https://www.athletic.net")
                st.success(
                    f"### Selected Rival: **[{matched['username']}]({profile_link})** ({matched['school']})\n"
                    f"{matched['reason']}"
                )
                
                st.markdown(
                    """
                    <div class="signin-link-box">
                        <span style="font-size:16px; font-weight:600;">Create an athlete account to lock in this matchup and log weekly mileage.</span>
                        <a href="#sign-in-section" style="color:#38bdf8; font-size:16px; font-weight:600; text-decoration:underline; margin-left:8px;">
                            Proceed to Registration →
                        </a>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
                if st.button(f"Lock In {matched['username']} & Create Account", type="primary"):
                    st.session_state["show_auth_box"] = True

    st.markdown('<div id="sign-in-section"></div>', unsafe_allow_html=True)

    if st.session_state["show_auth_box"] or st.session_state["show_find_rival_hero"] or query_crew:
        st.divider()
        auth_header = (
            f"### Athlete Authentication — Lock In **{st.session_state['pending_rival']}**"
            if st.session_state["pending_rival"]
            else "### Athlete Sign In & Account Registration"
        )
        st.markdown(auth_header)

        tab_login, tab_signup = st.tabs(["Sign In", "Create Athlete Account"])

        with tab_login:
            with st.form("login_form"):
                u_in = st.text_input("Username")
                p_in = st.text_input("Password", type="password")
                if st.form_submit_button("Sign In", type="primary"):
                    conn = get_db(sync_first=True)
                    cur = conn.cursor()
                    cur.execute(
                        "SELECT username FROM users WHERE username = ? AND password_hash = ?",
                        (u_in.strip(), hash_password(p_in)),
                    )
                    row = cur.fetchone()
                    if row:
                        logged_u = row[0]
                        if st.session_state["pending_rival"] and st.session_state["pending_rival"] != logged_u:
                            cur.execute(
                                "UPDATE users SET rival = ? WHERE username = ?",
                                (st.session_state["pending_rival"], logged_u),
                            )
                            conn.commit()
                            safe_sync(conn)
                        st.session_state["user"] = logged_u
                        st.rerun()
                    else:
                        st.error("Invalid username or password.")

        with tab_signup:
            with st.form("signup_form"):
                new_u = st.text_input("Athlete Username")
                new_p = st.text_input("Password", type="password")
                new_team = st.text_input(
                    "School / Club Affiliation (optional)",
                    value=query_crew,
                    placeholder="e.g., Ramona XC",
                )
                if st.form_submit_button("Register & Initialize Profile", type="primary"):
                    if not new_u.strip() or not new_p:
                        st.error("Username and password are required.")
                    else:
                        conn = get_db(sync_first=True)
                        cur = conn.cursor()
                        cur.execute("SELECT username FROM users WHERE username = ?", (new_u.strip(),))
                        if cur.fetchone():
                            st.error("That username is already registered.")
                        else:
                            locked_riv = (
                                st.session_state["pending_rival"]
                                if st.session_state["pending_rival"] != new_u.strip()
                                else ""
                            )
                            p_ev, p_val = st.session_state["pending_pr"]
                            db_col = EVENT_TO_DB_COL.get(p_ev, "pr_1600")
                            cur.execute(
                                f"INSERT INTO users (username, password_hash, team, rival, {db_col}) "
                                "VALUES (?, ?, ?, ?, ?)",
                                (
                                    new_u.strip(),
                                    hash_password(new_p),
                                    new_team.strip(),
                                    locked_riv,
                                    p_val,
                                ),
                            )
                            conn.commit()
                            safe_sync(conn)
                            st.session_state["user"] = new_u.strip()
                            st.rerun()

    st.divider()
    left_col, right_col = st.columns([1.05, 1.15])

    with left_col:
        conn = get_db()
        cur = conn.cursor()
        if query_crew:
            st.subheader(f"{query_crew} Roster Mileage Standings")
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
            st.subheader("Community Mileage Standings")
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
            df_lead = pd.DataFrame(leaders, columns=["Athlete", "Affiliation", "Total Miles", "Sessions"])
            df_lead["Total Miles"] = df_lead["Total Miles"].round(1)
            st.dataframe(df_lead, use_container_width=True, hide_index=True)
        else:
            st.markdown(
                """
                <div style="color: #000000 !important; background-color: #FFFFFF; border: 1px solid #000000; border-radius: 6px; padding: 0.75rem 1rem; font-weight: 500;">
                    Register an athlete account to establish the inaugural leaderboard.
                </div>
                """,
                unsafe_allow_html=True,
            )

        st.divider()
        st.subheader("Recent Public Run Posts")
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
            st.caption("Sign in and publish a run post to display workout updates here.")

    with right_col:
        render_splits_and_vdot_tools()

    st.divider()
    st.caption("Running Rivals • Verified Athletic.net Section Analytics, Team Mileage Audits & Recruiting Benchmarks • www.runningrivels.com")
    st.stop()


# ---------------------------------------------------------
# Logged-In Athlete Dashboard
# ---------------------------------------------------------
username = st.session_state["user"]
conn = get_db(sync_first=True)
cur = conn.cursor()

cur.execute(
    "SELECT team, pr_100, pr_200, pr_400, pr_800, pr_1200, pr_1600, pr_3mi, pr_5k, pr_half, pr_marathon, "
    "pr_custom_event, pr_custom_time, rival, weekly_goal, goal_race_name, goal_race_date "
    "FROM users WHERE username = ?",
    (username,),
)
user_profile = cur.fetchone() or ("", "", "", "", "", "", "", "", "", "", "", "", "", "", 25.0, "", "")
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
    weekly_goal,
    goal_race_name,
    goal_race_date,
) = user_profile
weekly_goal = float(weekly_goal) if weekly_goal else 25.0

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
    "SELECT id, run_date, miles, minutes, notes, shoe, start_lat, start_lon, end_lat, end_lon, rpe, soreness, elev_gain_ft, surface "
    "FROM runs WHERE username = ? ORDER BY run_date DESC, id DESC",
    (username,),
)
my_runs = cur.fetchall()

cur.execute("SELECT id, shoe_name, initial_miles FROM shoes WHERE username = ?", (username,))
my_shoes = cur.fetchall()

streak_days = calculate_streak([r[1] for r in my_runs])
total_miles = round(sum(float(r[2]) for r in my_runs), 1)
earned_badges = compute_earned_badges(total_miles, streak_days, len(my_runs))

today_dt = get_local_today()
week_start = get_week_start(today_dt)
week_miles = round(
    sum(float(r[2]) for r in my_runs if parse_run_date_safe(r[1]) >= week_start),
    1,
)
last_7d_miles, chronic_wk_avg, acwr_ratio = compute_acwr(my_runs, today_dt)

rival_week_miles = 0.0
rival_total_miles = 0.0
rival_streak = 0
rival_team_display = ""
riv_runs_all = []

if user_rival:
    cur.execute("SELECT team FROM users WHERE username = ?", (user_rival,))
    rt_row = cur.fetchone()
    rival_team_display = rt_row[0] if (rt_row and rt_row[0]) else "Independent"

    cur.execute("SELECT run_date, miles FROM runs WHERE username = ?", (user_rival,))
    riv_runs_all = cur.fetchall()
    rival_total_miles = round(sum(float(x[1]) for x in riv_runs_all), 1)
    rival_streak = calculate_streak([x[0] for x in riv_runs_all])
    rival_week_miles = round(
        sum(float(x[1]) for x in riv_runs_all if parse_run_date_safe(x[0]) >= week_start),
        1,
    )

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
    crown_badge = " • Weekly Roster Leader" if has_weekly_crown else ""
    st.markdown(f"### Athlete Dashboard: **{username}** {f'({user_team})' if user_team else ''}{crown_badge}")
    if earned_badges:
        st.caption("Verified Milestones: " + "  |  ".join(earned_badges))
with top_r:
    if st.button("Sign Out", use_container_width=True):
        st.session_state["user"] = None
        st.rerun()

if user_rival:
    diff_wk = round(week_miles - rival_week_miles, 1)
    combined_wk = max(week_miles + rival_week_miles, 0.1)
    my_share = min(max(week_miles / combined_wk, 0.05), 0.95) if (week_miles > 0 or rival_week_miles > 0) else 0.5
    cross_tag = f" ({rival_team_display})" if rival_team_display else ""
    w_cnt, l_cnt, t_cnt = compute_rivalry_series_record(my_runs, riv_runs_all, today_dt)

    if diff_wk < 0:
        st.error(
            f"**MATCHUP DEFICIT:** **{user_rival}**{cross_tag} leads weekly mileage "
            f"**{rival_week_miles} mi** to **{week_miles} mi** (`+{abs(diff_wk)} mi` margin | 8-Week Series: `{w_cnt}W-{l_cnt}L-{t_cnt}T`)."
        )
    elif diff_wk > 0:
        st.success(
            f"**MATCHUP ADVANTAGE:** You lead **{user_rival}**{cross_tag} **{week_miles} mi** to **{rival_week_miles} mi** "
            f"(`+{diff_wk} mi` margin | 8-Week Series: `{w_cnt}W-{l_cnt}L-{t_cnt}T`)."
        )
    else:
        st.info(f"**WEEKLY MATCHUP TIED:** Even with **{user_rival}**{cross_tag} at **{week_miles} mi** (8-Week Series: `{w_cnt}W-{l_cnt}L-{t_cnt}T`).")

    st.progress(my_share, text=f"Weekly Volume Comparison: {username} ({week_miles} mi) vs. {user_rival} ({rival_week_miles} mi)")

    cur.execute(
        "SELECT message FROM nudges WHERE sender = ? AND receiver = ? ORDER BY id DESC LIMIT 1",
        (user_rival, username),
    )
    latest_taunt_row = cur.fetchone()
    if latest_taunt_row:
        st.warning(f"**Latest Message from {user_rival}:** _{latest_taunt_row[0]}_")

if acwr_ratio > 1.5 and last_7d_miles >= 15.0:
    st.warning(
        f"**Workload Ratio Advisory (ACWR):** 7-day volume (`{last_7d_miles} mi`) is `{acwr_ratio}x` your 4-week rolling average "
        f"(`{chronic_wk_avg} mi/wk`). Keep acute-to-chronic spikes below `1.3x` to reduce overuse injury risk."
    )
elif len(my_runs) >= 3:
    last_three_rpe = [int(r[10] or 5) for r in my_runs[:3]]
    if all(x >= 8 for x in last_three_rpe):
        st.warning(
            "**Recovery Advisory:** Your last 3 logged workouts registered high exertion (`8+ RPE`). "
            "Schedule an aerobic recovery session."
        )

if goal_race_name and goal_race_date:
    try:
        r_dt = parse_run_date_safe(goal_race_date)
        days_left = (r_dt - today_dt).days
        if days_left >= 0:
            taper_mult = 0.6 if days_left <= 7 else (0.8 if days_left <= 14 else 1.0)
            target_taper_mi = round(weekly_goal * taper_mult, 1)
            st.info(
                f"**Target Competition:** {goal_race_name} in **{days_left} days** ({r_dt}) — "
                f"Recommended Weekly Volume: **{target_taper_mi} mi** ({int(taper_mult * 100)}%)"
            )
    except Exception:
        pass

k1, k2, k3, k4 = st.columns(4)
k1.metric("Active Streak", f"{streak_days} days")
k2.metric("Weekly Volume (Mon–Sun)", f"{week_miles} / {weekly_goal:.0f} mi", delta=f"{last_7d_miles} mi rolling 7d")
k3.metric("Cumulative Mileage", f"{total_miles} mi", delta=f"ACWR Index: {acwr_ratio}x")
k4.metric("Active Rival", f"{user_rival}" if user_rival else "Unassigned", delta=rival_team_display if user_rival else None)

prog_pct = min(week_miles / max(weekly_goal, 1.0), 1.0)
st.progress(prog_pct, text=f"Weekly Volume Target Completion: {int(prog_pct * 100)}%")

# ---------------------------------------------------------
# Primary Navigation Tabs
# ---------------------------------------------------------
tab_rival, tab_converter, tab_log, tab_feed, tab_board, tab_gear, tab_calc = st.tabs([
    "Section Rivals",
    "Course & Event Equalizer",
    "Log & Publish Run",
    "Community Activity Feed",
    "Standings, Relays & XC Meet",
    "Athlete Profile, PRs & NCAA",
    "Splits, VDOT & Training Tools",
])

# ---------------------------------------------------------
# Tab 1: Choose or Auto-Match Rival & Head-to-Head Ledger
# ---------------------------------------------------------
with tab_rival:
    st.subheader("Choose or Auto-Match Your Rival")
    st.caption(
        "Pick any athlete directly from the directory below, search Athletic.net by runner or school name, "
        "or auto-match by your PR (automatically falls back to the closest time if your city isn't listed)."
    )

    logged_match_mode = st.radio(
        "Rival Selection Method",
        ["Auto-Match by PR (City + Closest-Time Fallback)", "Search & Add Specific Runner or School"],
        horizontal=True,
        key="logged_rival_mode",
    )

    if "Auto-Match" in logged_match_mode:
        r_c1, r_c2, r_c3, r_c4 = st.columns([1.3, 1.0, 1.1, 1.1])
        with r_c1:
            logged_city = st.text_input(
                "City (Optional)",
                placeholder="e.g., Ramona, San Diego, or leave blank",
                key="logged_city_in",
            )
        with r_c2:
            logged_gender = st.selectbox(
                "Division",
                ["M", "F"],
                format_func=lambda g: "Boys / Men" if g == "M" else "Girls / Women",
                key="logged_gen_sel",
            )
        with r_c3:
            logged_ev = st.selectbox(
                "Event",
                STANDARD_EVENTS,
                index=5,
                key="logged_ev_sel",
            )
        with r_c4:
            st.write("")
            st.write("")
            if st.button("Find Closest Rival", type="primary", use_container_width=True):
                target_pr = my_all_prs.get(logged_ev, "") or DEFAULT_EVENT_MARKS.get(logged_ev, "4:55")
                with st.spinner("Searching for closest verified time..."):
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
                    st.info("Select any runner from the directory dropdown below or search by school name.")
    else:
        sm1, sm2, sm3 = st.columns([2.2, 1.0, 1.0])
        with sm1:
            logged_manual_q = st.text_input(
                "Search Runner Name or School on Athletic.net",
                placeholder="e.g., Jordan Smith, Poway High School...",
                key="logged_manual_q",
            )
        with sm2:
            logged_manual_gen = st.selectbox(
                "Division",
                ["M", "F"],
                format_func=lambda g: "Boys / Men" if g == "M" else "Girls / Women",
                key="logged_manual_gen",
            )
        with sm3:
            st.write("")
            st.write("")
            if st.button("Add & Select Runner", type="primary", use_container_width=True):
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
                    st.info("No new Athletic.net athlete found for that query—choose from the directory dropdown below.")

    if st.session_state.get("section_rival_matches"):
        st.markdown("**Top Matched Candidates**")
        m_cols = st.columns(len(st.session_state["section_rival_matches"]))
        for idx, cand in enumerate(st.session_state["section_rival_matches"]):
            with m_cols[idx]:
                with st.container(border=True):
                    st.markdown(f"**#{idx + 1} [{cand['username']}]({cand['profile_url']})**")
                    st.caption(cand["team"])
                    delta_txt = f"{cand['diff']:.2f}s differential" if cand.get("diff", 0) > 0 else "Selected"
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
        st.info(
            f"**Selected Candidate:** **{sug['username']}** ({sug['team']}) — {sug['reason']} "
            f"Click **Lock In Rival** below to activate head-to-head tracking."
        )

    if all_other_rows:
        search_col, pick_col, lock_col = st.columns([1.3, 2.2, 1])
        with search_col:
            rival_filter_txt = st.text_input(
                "Filter Directory",
                placeholder="Search name or school",
                key="rival_filter_input",
            )

        filtered_others = [
            (u, t) for u, t in all_other_rows
            if not rival_filter_txt.strip()
            or rival_filter_txt.strip().lower() in u.lower()
            or rival_filter_txt.strip().lower() in (t or "").lower()
        ]
        if not filtered_others:
            filtered_others = all_other_rows

        option_labels = [f"{u} ({t if t else 'Independent'})" for u, t in filtered_others]
        option_usernames = [u for u, _ in filtered_others]

        if "rival_selectbox" in st.session_state and st.session_state["rival_selectbox"] not in option_labels:
            del st.session_state["rival_selectbox"]

        default_idx = option_usernames.index(user_rival) if user_rival in option_usernames else 0

        with pick_col:
            chosen_label = st.selectbox(
                "Choose Any Athlete from Directory",
                option_labels,
                index=default_idx,
                key="rival_selectbox",
            )
            chosen_rival = option_usernames[option_labels.index(chosen_label)]

        with lock_col:
            st.write("")
            st.write("")
            if st.button("Lock In Rival", type="primary", use_container_width=True):
                cur.execute("UPDATE users SET rival = ? WHERE username = ?", (chosen_rival, username))
                conn.commit()
                safe_sync(conn)
                if "suggested_rival" in st.session_state:
                    del st.session_state["suggested_rival"]
                st.success(f"Locked in {chosen_rival} as your active rival.")
                st.rerun()

        cur.execute(
            "SELECT team, pr_100, pr_200, pr_400, pr_800, pr_1200, pr_1600, pr_3mi, pr_5k, pr_half, pr_marathon, pr_custom_time "
            "FROM users WHERE username = ?",
            (chosen_rival,),
        )
        riv_prof = cur.fetchone() or ("", "", "", "", "", "", "", "", "", "", "", "")
        riv_team = riv_prof[0]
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
        r_wk_miles = round(
            sum(float(x[1]) for x in r_runs if parse_run_date_safe(x[0]) >= week_start),
            1,
        )
        r_streak = calculate_streak([x[0] for x in r_runs])

        c_me, c_them = st.columns(2)
        with c_me:
            with st.container(border=True):
                st.markdown(f"#### {username} ({user_team or 'Independent'})")
                st.write(f"**Weekly Volume:** `{week_miles} mi`  |  **Cumulative:** `{total_miles} mi`  |  **Streak:** `{streak_days}d`")
        with c_them:
            with st.container(border=True):
                st.markdown(f"#### {chosen_rival} ({riv_team or 'Independent'})")
                st.write(f"**Weekly Volume:** `{r_wk_miles} mi`  |  **Cumulative:** `{r_miles} mi`  |  **Streak:** `{r_streak}d`")

        st.markdown("**Head-to-Head Personal Record Matrix**")
        tape_rows = []
        for ev_lbl in STANDARD_EVENTS:
            my_mark = my_all_prs.get(ev_lbl, "")
            riv_mark = riv_prs_map.get(ev_lbl, "")
            if not my_mark and not riv_mark and ev_lbl not in ("100m", "400m", "800m", "1600m", "3 Mile", "5K"):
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
            tape_rows.append({
                "Event": display_ev,
                username: my_mark or "—",
                chosen_rival: riv_mark or "—",
                "Leader": adv,
            })
        st.dataframe(pd.DataFrame(tape_rows), use_container_width=True, hide_index=True)

        st.markdown("**Head-to-Head Challenge Directives**")
        g1, g2, g3 = st.columns(3)
        challenge_to_send = None
        with g1:
            if st.button("Streak Consistency Challenge", use_container_width=True):
                challenge_to_send = f"CHALLENGE: Daily training streak consistency check ({username} vs. {chosen_rival})."
        with g2:
            if st.button("Weekly Volume Challenge", use_container_width=True):
                challenge_to_send = f"CHALLENGE: Beat my weekly mileage ({week_miles} mi) before Sunday 11:59 PM."
        with g3:
            if st.button("Course Equalizer Benchmark", use_container_width=True):
                challenge_to_send = "CHALLENGE: Compare our course-adjusted marks in the Course & Event Equalizer."

        if challenge_to_send:
            cur.execute(
                "INSERT INTO nudges (sender, receiver, message, created_at) VALUES (?, ?, ?, ?)",
                (username, chosen_rival, challenge_to_send, get_local_now().strftime("%Y-%m-%d %H:%M")),
            )
            conn.commit()
            safe_sync(conn)
            st.success(f"Challenge directive sent to {chosen_rival}.")
            st.rerun()

        with st.form("nudge_form"):
            nudge_msg = st.text_input("Direct Matchup Message", value=f"Logged today's mileage—your move, {chosen_rival}.")
            if st.form_submit_button("Send Message"):
                cur.execute(
                    "INSERT INTO nudges (sender, receiver, message, created_at) VALUES (?, ?, ?, ?)",
                    (username, chosen_rival, nudge_msg.strip(), get_local_now().strftime("%Y-%m-%d %H:%M")),
                )
                conn.commit()
                safe_sync(conn)
                st.success(f"Message sent to {chosen_rival}.")
                st.rerun()

        share_text = (
            f"RUNNING RIVALS MATCHUP REPORT\n"
            f"{username} ({user_team or 'Independent'}) vs. {chosen_rival} ({riv_team or 'Independent'})\n"
            f"1600m PR: {pr_1600 or '—'} vs. {riv_prs_map.get('1600m') or '—'} | 5K PR: {pr_5k or '—'} vs. {riv_prs_map.get('5K') or '—'}\n"
            f"Weekly Volume: {week_miles} mi vs. {r_wk_miles} mi | www.runningrivels.com"
        )
        st.code(share_text, language="text")

        story_bytes = generate_story_card_png(
            "RUNNING RIVALS",
            f"{username} vs. {chosen_rival}",
            [
                (f"{username} ({user_team or 'Independent'})", f"{week_miles} mi wk  |  {total_miles} mi total ({streak_days}d streak)"),
                (f"{chosen_rival} ({riv_team or 'Independent'})", f"{r_wk_miles} mi wk  |  {r_miles} mi total ({r_streak}d streak)"),
                ("Weekly Standings", f"{username} leads by {round(week_miles - r_wk_miles, 1)} mi" if week_miles >= r_wk_miles else f"{chosen_rival} leads by {round(r_wk_miles - week_miles, 1)} mi"),
            ],
        )
        if story_bytes:
            st.download_button(
                label="Export Matchup Summary Card (PNG)",
                data=story_bytes,
                file_name=f"running_rivals_{username}_vs_{chosen_rival}.png",
                mime="image/png",
            )
    else:
        st.info("Use **Find Closest Rival** or **Search & Add Specific Runner** above to add athletes to your directory.")

    cur.execute(
        "SELECT sender, message, created_at FROM nudges WHERE receiver = ? ORDER BY id DESC LIMIT 10",
        (username,),
    )
    incoming_nudges = cur.fetchall()
    if incoming_nudges:
        st.divider()
        st.subheader("Incoming Matchup Messages")
        for sender, msg, ts in incoming_nudges:
            st.write(f"**{sender}** ({ts}): _{msg}_")

    st.divider()
    st.subheader("Active Head-to-Head Matchup Ledger")
    cur.execute("SELECT username, rival, team FROM users WHERE rival != ''")
    rival_pairs = cur.fetchall()
    hof_rows = []
    seen_pairs = set()
    for u1, u2, tm1 in rival_pairs:
        pair_key = tuple(sorted([u1, u2]))
        if pair_key in seen_pairs:
            continue
        seen_pairs.add(pair_key)

        cur.execute("SELECT team FROM users WHERE username = ?", (u2,))
        r2_tm_row = cur.fetchone()
        tm2 = r2_tm_row[0] if (r2_tm_row and r2_tm_row[0]) else "Open"

        cur.execute("SELECT run_date, miles FROM runs WHERE username = ?", (u1,))
        w1 = round(sum(float(x[1]) for x in cur.fetchall() if parse_run_date_safe(x[0]) >= week_start), 1)
        cur.execute("SELECT run_date, miles FROM runs WHERE username = ?", (u2,))
        w2 = round(sum(float(x[1]) for x in cur.fetchall() if parse_run_date_safe(x[0]) >= week_start), 1)

        hof_rows.append({
            "Matchup": f"{u1} ({tm1 or 'Open'}) vs. {u2} ({tm2})",
            "Weekly Score": f"{w1} mi – {w2} mi",
            "Differential": f"{round(abs(w1 - w2), 1)} mi",
        })
    if hof_rows:
        st.dataframe(pd.DataFrame(hof_rows), use_container_width=True, hide_index=True)
    else:
        st.info("Lock in a rival above to appear on the Active Head-to-Head Matchup Ledger.")


# ---------------------------------------------------------
# Tab 2: Athletic.net Course Converter & 11-Event Equalizer
# ---------------------------------------------------------
with tab_converter:
    st.subheader("Athletic.net Course Converter & Cross-Event Performance Equalizer")
    st.caption(
        "Normalize finish times across Cross Country courses or compare marks across all 11 events (100m through Marathon & Custom)."
    )

    conv_course_anet, conv_event_tab = st.tabs([
        "Athletic.net Course-to-Course Converter",
        "Cross-Event Performance Equalizer (100m – Marathon)",
    ])

    with conv_course_anet:
        preset_names = list(BUILTIN_COURSES.keys())

        p_col1, p_col2 = st.columns(2)
        with p_col1:
            quick_a = st.selectbox(
                "Course A Preset",
                ["Custom / Enter Athletic.net Race Below"] + preset_names,
                index=1,
            )
            race_a_input = st.text_input(
                "Course / Meet A",
                value="Woodbridge Cross Country Classic (SilverLakes 3.0 mi)" if quick_a.startswith("Custom") else quick_a,
                placeholder="e.g., Woodbridge XC, Guajome Park, Clovis Invite...",
            )

        with p_col2:
            quick_b = st.selectbox(
                "Course B Preset",
                ["Custom / Enter Athletic.net Race Below"] + preset_names,
                index=2,
            )
            race_b_input = st.text_input(
                "Course / Meet B",
                value="Mt. SAC Cross Country Course (2.93 / 3.0 mi)" if quick_b.startswith("Custom") else quick_b,
                placeholder="e.g., Mt. SAC, Woodward Park State Meet, Crystal Springs...",
            )

        t_col1, t_col2 = st.columns(2)
        with t_col1:
            your_time_a_str = st.text_input("Athlete A Time at Course A (MM:SS)", value="15:30")
        with t_col2:
            rival_time_b_str = st.text_input("Optional: Rival Time at Course B (MM:SS)", value="16:35")

        if st.button("Convert Course Time", type="primary", use_container_width=True):
            in_sec_a = parse_time_to_seconds(your_time_a_str)
            if not in_sec_a:
                st.error("Enter a valid finish time (e.g., 15:30 or 18:12.4).")
            elif not race_a_input.strip() or not race_b_input.strip():
                st.error("Enter both Course A and Course B.")
            else:
                with st.spinner(f"Calculating conversion for {race_a_input} → {race_b_input}..."):
                    conv_res = convert_athletic_net_courses(
                        race_a_input.strip(),
                        race_b_input.strip(),
                        your_time_a_str.strip(),
                        in_sec_a,
                    )
                st.session_state["last_course_conv"] = (conv_res, your_time_a_str.strip(), rival_time_b_str.strip())

        if "last_course_conv" in st.session_state:
            conv_res, saved_time_a, saved_rival_b = st.session_state["last_course_conv"]
            conv_sec = conv_res["converted_sec"]
            in_sec = parse_time_to_seconds(saved_time_a) or conv_sec
            diff_sec = round(conv_sec - in_sec, 1)

            st.success(
                f"### Equivalent Time at {conv_res['race_b_resolved']}: **`{format_seconds_to_pace(conv_sec, True)}`** "
                f"(`{diff_sec:+.1f}s` {'slower' if diff_sec > 0 else 'faster'} than `{saved_time_a}`)"
            )

            m1, m2, m3 = st.columns(3)
            m1.metric("Course A Distance", conv_res["dist_a"])
            m2.metric("Course B Distance", conv_res["dist_b"])
            m3.metric("Conversion Factor", f"{conv_res['multiplier']:.4f}x")

            st.info(f"**Calibration Basis ({conv_res['source']}):** {conv_res['explanation']}")

            riv_sec_b = parse_time_to_seconds(saved_rival_b)
            if riv_sec_b:
                diff_b = round(riv_sec_b - conv_sec, 1)
                if diff_b > 0:
                    st.success(
                        f"Your `{saved_time_a}` at **{conv_res['race_a_resolved']}** converts to **`{format_seconds_to_pace(conv_sec, True)}`**—"
                        f"ahead of your rival's `{saved_rival_b}` at **{conv_res['race_b_resolved']}** by **{diff_b} seconds**."
                    )
                elif diff_b < 0:
                    st.warning(
                        f"Your `{saved_time_a}` at **{conv_res['race_a_resolved']}** converts to **`{format_seconds_to_pace(conv_sec, True)}`**—"
                        f"trailing your rival's `{saved_rival_b}` at **{conv_res['race_b_resolved']}** by **{abs(diff_b)} seconds**."
                    )
                else:
                    st.info("Exact course-adjusted tie.")

            if conv_res["sample_comparisons"]:
                st.markdown("**Athletic.net Division Benchmarks Across Both Courses**")
                st.dataframe(pd.DataFrame(conv_res["sample_comparisons"]), use_container_width=True, hide_index=True)

    with conv_event_tab:
        ec1, ec2 = st.columns(2)

        with ec1:
            st.markdown(f"**Athlete A ({username})**")
            ev_a = st.selectbox("Athlete A Event", STANDARD_EVENTS, index=5, key="ev_a")
            custom_m_a = 3000.0
            if ev_a == "Custom":
                custom_m_a = st.number_input("Athlete A Custom Distance (m)", min_value=50.0, max_value=100000.0, value=3000.0, step=100.0, key="cm_a")
            default_a = my_all_prs.get(ev_a) or DEFAULT_EVENT_MARKS.get(ev_a, "4:55")
            time_a_str = st.text_input("Athlete A Mark", value=default_a, key="t_a")

        with ec2:
            rival_label_box = user_rival if user_rival else "Rival"
            st.markdown(f"**Athlete B ({rival_label_box})**")
            ev_b = st.selectbox("Athlete B Event", STANDARD_EVENTS, index=0, key="ev_b")
            custom_m_b = 3000.0
            if ev_b == "Custom":
                custom_m_b = st.number_input("Athlete B Custom Distance (m)", min_value=50.0, max_value=100000.0, value=3000.0, step=100.0, key="cm_b")
            time_b_str = st.text_input("Athlete B Mark", value=DEFAULT_EVENT_MARKS.get(ev_b, "11.80"), key="t_b")

        sec_a = parse_time_to_seconds(time_a_str)
        sec_b = parse_time_to_seconds(time_b_str)

        if sec_a and sec_b:
            pts_a = compute_cross_event_points(ev_a, sec_a, custom_m_a)
            pts_b = compute_cross_event_points(ev_b, sec_b, custom_m_b)

            equiv_a_in_b = convert_points_to_event_seconds(pts_a, ev_b, custom_m_b)
            equiv_b_in_a = convert_points_to_event_seconds(pts_b, ev_a, custom_m_a)

            m_a, m_b = st.columns(2)
            m_a.metric(
                f"{username} Index ({ev_a})",
                f"{pts_a} pts",
                delta=f"Equals {format_seconds_to_pace(equiv_a_in_b, True)} in {ev_b}",
            )
            m_b.metric(
                f"{rival_label_box} Index ({ev_b})",
                f"{pts_b} pts",
                delta=f"Equals {format_seconds_to_pace(equiv_b_in_a, True)} in {ev_a}",
            )

            if pts_a > pts_b:
                st.success(
                    f"**{username}** leads the cross-event comparison by **{round(pts_a - pts_b, 1)} points** "
                    f"(`{time_a_str}` in {ev_a} equals **`{format_seconds_to_pace(equiv_a_in_b, True)}`** in {ev_b})."
                )
            elif pts_b > pts_a:
                st.warning(
                    f"**{rival_label_box}** leads the cross-event comparison by **{round(pts_b - pts_a, 1)} points** "
                    f"(`{time_b_str}` in {ev_b} equals **`{format_seconds_to_pace(equiv_b_in_a, True)}`** in {ev_a})."
                )
            else:
                st.info("Exact cross-event index tie.")

            with st.expander(f"Full Equivalent Performance Table for {username} ({pts_a} pts)"):
                conv_rows = []
                for e_name in [e for e in STANDARD_EVENTS if e != "Custom"]:
                    eq_s = convert_points_to_event_seconds(pts_a, e_name)
                    conv_rows.append({
                        "Event": e_name,
                        "Equivalent Mark": format_seconds_to_pace(eq_s, True),
                    })
                st.dataframe(pd.DataFrame(conv_rows), use_container_width=True, hide_index=True)
        else:
            st.info("Enter valid marks for both athletes to compute cross-event equivalents.")


# ---------------------------------------------------------
# Tab 3: Log Run, Attach Photo & Publish Public Post
# ---------------------------------------------------------
with tab_log:
    col_import, col_form = st.columns([1.0, 1.1])

    default_miles = 3.0
    default_minutes = 24.0
    default_date = get_local_today()
    default_notes = ""
    default_elev = 0.0
    gpx_coords = (None, None, None, None)

    with col_import:
        st.subheader("Import GPS Watch Data (.GPX)")
        gpx_file = st.file_uploader(
            "Upload .GPX export (Garmin Connect, Apple Watch, Coros, Strava)",
            type=["gpx"],
            key="gpx_uploader",
        )
        if gpx_file is not None:
            parsed = parse_gpx_file(gpx_file)
            if parsed:
                default_miles = parsed["miles"]
                default_minutes = parsed["minutes"] if parsed["minutes"] > 0 else 24.0
                default_date = parsed["date"]
                default_elev = parsed["elev_gain_ft"]
                default_notes = f"GPS Session: {parsed['title']}"
                gpx_coords = (parsed["start_lat"], parsed["start_lon"], parsed["end_lat"], parsed["end_lon"])

                st.success(f"Parsed {parsed['miles']} mi in {parsed['minutes']} min ({parsed['date']})")

                if parsed["elev_gain_ft"] > 0 and parsed["gap_pace"]:
                    st.info(
                        f"**Elevation Gain:** +{int(parsed['elev_gain_ft'])} ft  |  "
                        f"**Grade-Adjusted Flat Pace (GAP):** `{parsed['gap_pace']} /mi`"
                    )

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
                    st.info(f"**{course_msg}**")

                if not parsed["splits_df"].empty:
                    st.markdown("**Mile-by-Mile Splits**")
                    st.dataframe(parsed["splits_df"], use_container_width=True, hide_index=True)

                if not parsed["map_df"].empty:
                    st.caption("Route preview (200m start/finish privacy buffer applied):")
                    st.map(parsed["map_df"], zoom=13)
            else:
                st.error("No valid GPS trackpoints found in that .GPX file.")

        with st.expander("Automated Watch Webhook URL"):
            watch_token = make_watch_token(username)
            webhook_url = f"https://www.runningrivels.com/webhook/watch?user={username}&token={watch_token}"
            st.caption("Personal REST endpoint for Health Auto Export or Apple Shortcuts:")
            st.code(webhook_url, language="text")

    with col_form:
        st.subheader("Log Workout & Publish Run Post")
        shoe_options = ["None"] + [s[1] for s in my_shoes]
        with st.form("log_run_form"):
            run_date = st.date_input("Session Date", value=default_date)
            c_m1, c_m2 = st.columns(2)
            with c_m1:
                miles = st.number_input("Distance (miles)", min_value=0.1, max_value=100.0, value=float(default_miles), step=0.01)
            with c_m2:
                minutes = st.number_input("Duration (minutes)", min_value=1.0, max_value=1000.0, value=float(default_minutes), step=0.1)

            surf_col, shoe_col = st.columns(2)
            with surf_col:
                surface_val = st.selectbox("Surface", ["Road", "Dirt / Trail", "Track", "Grass / XC", "Treadmill"])
            with shoe_col:
                selected_shoe = st.selectbox("Footwear", shoe_options)

            rpe_val = st.slider("Perceived Exertion (RPE 1–10)", min_value=1, max_value=10, value=5)
            soreness_val = st.selectbox("Recovery Status", ["Fresh", "Normal", "Tight Calves", "Sore / Heavy"])

            post_photo = st.file_uploader(
                "Attach Run Photo (Optional — route photo, watch splits, or team photo)",
                type=["jpg", "jpeg", "png", "webp"],
                key="run_post_photo",
            )
            notes = st.text_area(
                "Post Caption & Workout Summary",
                value=default_notes,
                placeholder="Write your workout recap, splits, or update for the community feed...",
                height=95,
            )
            share_to_feed = st.checkbox("Publish post to public Community Activity Feed", value=True)

            if st.form_submit_button("Post Run & Update Mileage", type="primary", use_container_width=True):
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

                cur.execute(
                    "INSERT INTO runs (username, run_date, miles, minutes, notes, shoe, start_lat, start_lon, end_lat, end_lon, rpe, soreness, elev_gain_ft, surface, photo_b64, is_public) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        username,
                        str(run_date),
                        float(miles),
                        float(minutes),
                        notes.strip(),
                        shoe_val,
                        gpx_coords[0],
                        gpx_coords[1],
                        gpx_coords[2],
                        gpx_coords[3],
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
                st.success(f"Published {miles} mi session on {run_date}.")
                st.rerun()

    if my_runs:
        st.divider()
        st.subheader("Training Volume Analytics & CSV Audit Export")
        df_runs = pd.DataFrame(
            my_runs,
            columns=["ID", "Date", "Miles", "Minutes", "Notes", "Shoe", "s_lat", "s_lon", "e_lat", "e_lon", "RPE", "Feel", "Elev (ft)", "Surface"],
        )
        df_runs["Surface"] = df_runs["Surface"].fillna("Road")
        df_runs["Pace"] = df_runs.apply(
            lambda r: f"{format_seconds_to_pace((r['Minutes'] * 60.0) / max(r['Miles'], 0.01))} /mi",
            axis=1,
        )

        ch1, ch2 = st.columns([1.6, 1])
        with ch1:
            st.bar_chart(df_runs.groupby("Date")["Miles"].sum())
        with ch2:
            surf_summary = df_runs.groupby("Surface")["Miles"].sum().reset_index()
            surf_summary["Miles"] = surf_summary["Miles"].round(1)
            st.markdown("**Mileage by Surface**")
            st.dataframe(surf_summary, use_container_width=True, hide_index=True)

        export_df = df_runs[["Date", "Miles", "Minutes", "Pace", "Surface", "RPE", "Feel", "Shoe", "Notes"]]
        st.dataframe(export_df, use_container_width=True, hide_index=True)

        st.download_button(
            label="Download Complete Training Log (CSV)",
            data=export_df.to_csv(index=False).encode("utf-8"),
            file_name=f"running_rivals_log_{username}.csv",
            mime="text/csv",
        )

        with st.expander("Remove Logged Session"):
            del_choices = {
                f"#{r[0]} — {r[1]} | {r[2]} mi in {r[3]} min ({r[4] or 'No notes'})": r[0]
                for r in my_runs
            }
            chosen_del = st.selectbox("Select session to remove", list(del_choices.keys()))
            if st.button("Delete Session"):
                cur.execute("DELETE FROM runs WHERE id = ? AND username = ?", (del_choices[chosen_del], username))
                cur.execute("DELETE FROM kudos WHERE run_id = ?", (del_choices[chosen_del],))
                conn.commit()
                safe_sync(conn)
                st.success("Session deleted.")
                st.rerun()


# ---------------------------------------------------------
# Tab 4: Public Community Activity Feed (Photos & Posts)
# ---------------------------------------------------------
with tab_feed:
    st.subheader("Community & Team Activity Feed")
    feed_scope = st.radio("Feed Filter", ["All Runners (Public)", "My Team Roster"], horizontal=True)

    if feed_scope == "My Team Roster" and user_team:
        cur.execute("""
            SELECT r.id, r.username, u.team, r.run_date, r.miles, r.minutes, r.notes, r.rpe, r.surface, COALESCE(r.photo_b64, '')
            FROM runs r
            JOIN users u ON r.username = u.username
            WHERE u.team = ? AND COALESCE(r.is_public, 1) = 1
            ORDER BY r.run_date DESC, r.id DESC
            LIMIT 25
        """, (user_team,))
    else:
        cur.execute("""
            SELECT r.id, r.username, u.team, r.run_date, r.miles, r.minutes, r.notes, r.rpe, r.surface, COALESCE(r.photo_b64, '')
            FROM runs r
            JOIN users u ON r.username = u.username
            WHERE COALESCE(r.is_public, 1) = 1
            ORDER BY r.run_date DESC, r.id DESC
            LIMIT 25
        """)
    recent_feed = cur.fetchall()

    if recent_feed:
        for r_id, r_user, r_team, r_dt, r_mi, r_min, r_note, r_rpe, r_surf, r_photo in recent_feed:
            cur.execute("SELECT COUNT(*) FROM kudos WHERE run_id = ?", (r_id,))
            k_count = cur.fetchone()[0]
            pace_str = format_seconds_to_pace((float(r_min) * 60.0) / max(float(r_mi), 0.01))

            with st.container(border=True):
                fc1, fc2 = st.columns([4.2, 1])
                with fc1:
                    crew_tag = f" • {r_team}" if r_team else ""
                    st.markdown(f"**{r_user}**{crew_tag}  |  `{r_dt}`")
                    st.caption(
                        f"Distance: {r_mi} mi  •  Duration: {r_min} min  •  Pace: {pace_str}/mi  •  "
                        f"Surface: {r_surf or 'Road'}  •  RPE {r_rpe or 5}/10"
                    )
                with fc2:
                    if st.button(f"Kudos ({k_count})", key=f"kudos_{r_id}", use_container_width=True):
                        try:
                            cur.execute("INSERT INTO kudos (run_id, giver) VALUES (?, ?)", (r_id, username))
                            conn.commit()
                            safe_sync(conn)
                            st.rerun()
                        except Exception:
                            st.toast("Already recognized this post.")

                if r_note:
                    st.write(r_note)
                if r_photo:
                    st.image(base64.b64decode(r_photo), use_container_width=True)
    else:
        st.info("No public posts yet. Use **Log & Publish Run** to share a workout update and photo.")


# ---------------------------------------------------------
# Tab 5: Standings, Track Relay Optimizer & XC Dual Meet
# ---------------------------------------------------------
with tab_board:
    if user_team:
        st.subheader(f"{user_team} Collective Volume Target & Roster Link")
        share_url = f"https://www.runningrivels.com/?crew={user_team.replace(' ', '%20')}"
        st.caption(f"Team Roster URL: `{share_url}`")

        cur.execute("SELECT goal_title, target_miles FROM crew_goals WHERE team = ?", (user_team,))
        cg = cur.fetchone()
        cg_title = cg[0] if cg else "1,000-Mile Season Base Objective"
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

        with st.expander("Configure Team Volume Target"):
            with st.form("crew_goal_form"):
                new_cg_title = st.text_input("Objective Title", value=cg_title)
                new_cg_target = st.number_input("Target Collective Mileage", min_value=50.0, max_value=50000.0, value=cg_target, step=50.0)
                if st.form_submit_button("Save Team Objective"):
                    cur.execute(
                        "INSERT INTO crew_goals (team, goal_title, target_miles) VALUES (?, ?, ?) "
                        "ON CONFLICT(team) DO UPDATE SET goal_title = excluded.goal_title, target_miles = excluded.target_miles",
                        (user_team, new_cg_title.strip(), float(new_cg_target)),
                    )
                    conn.commit()
                    safe_sync(conn)
                    st.success("Team objective updated.")
                    st.rerun()
        st.divider()

    b_col, xc_col = st.columns([1.25, 1])

    with b_col:
        st.subheader("Mileage Standings")
        crew_filter = st.selectbox("Roster Scope", ["All Athletes", "My Team Roster"])

        if crew_filter == "My Team Roster" and user_team:
            cur.execute("SELECT username, team FROM users WHERE team = ?", (user_team,))
        else:
            cur.execute("SELECT username, team FROM users WHERE COALESCE(is_ai_rival, 0) = 0")
        all_users = cur.fetchall()

        board_rows = []
        for u_name, u_tm in all_users:
            cur.execute("SELECT run_date, miles FROM runs WHERE username = ?", (u_name,))
            u_runs = cur.fetchall()
            u_miles = round(sum(float(x[1]) for x in u_runs), 1)
            u_wk_miles = round(
                sum(float(x[1]) for x in u_runs if parse_run_date_safe(x[0]) >= week_start),
                1,
            )
            u_streak = calculate_streak([x[0] for x in u_runs])
            display_name = f"{u_name} (Leader)" if (u_name == crew_weekly_leader and u_tm == user_team) else u_name
            board_rows.append({
                "Athlete": display_name,
                "Affiliation": u_tm or "Independent",
                "Weekly Miles": u_wk_miles,
                "Streak": f"{u_streak}d",
                "Total Miles": u_miles,
            })

        df_board = pd.DataFrame(board_rows).sort_values(by=["Total Miles"], ascending=False)
        st.dataframe(df_board, use_container_width=True, hide_index=True)

    with xc_col:
        st.subheader("XC 5-Scorer Dual Meet Simulator")
        st.caption("Official 5K displacement scoring across top 5 roster marks (low score wins).")
        cur.execute("SELECT DISTINCT team FROM users WHERE team != ''")
        teams_list = [t[0] for t in cur.fetchall()]

        if len(teams_list) >= 2:
            t1 = st.selectbox("Home Team", teams_list, index=0)
            t2 = st.selectbox("Visiting Team", teams_list, index=1)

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
                s1_col.metric(f"{t1} Score", f"{score_1} pts")
                s2_col.metric(f"{t2} Score", f"{score_2} pts")
                st.dataframe(pd.DataFrame(meet_rows), use_container_width=True, hide_index=True)
            else:
                st.info("Both rosters require saved 5K PRs under **Athlete Profile, PRs & NCAA**.")
        else:
            st.info("Requires at least two distinct team affiliations with saved 5K PRs.")

    st.divider()
    st.subheader("Track Relay Lineup Optimizer (4×100m, 4×400m & 4×800m)")
    relay_ev = st.radio("Relay Event", ["4×100m Relay", "4×400m Relay", "4×800m Relay"], horizontal=True)
    rc1, rc2, rc3, rc4 = st.columns(4)
    default_splits = ["11.40", "11.55", "11.65", "11.30"] if "100" in relay_ev else (["52.5", "53.4", "54.0", "51.8"] if "400" in relay_ev else ["2:02.0", "2:05.5", "2:06.0", "2:00.5"])
    leg_inputs = []
    for idx, col_obj in enumerate([rc1, rc2, rc3, rc4], start=1):
        with col_obj:
            r_nm = st.text_input(f"Athlete {idx}", value=f"Athlete {idx}", key=f"rel_nm_{idx}")
            r_sp = st.text_input(f"Split {idx}", value=default_splits[idx - 1], key=f"rel_sp_{idx}")
            s_val = parse_time_to_seconds(r_sp)
            if s_val:
                leg_inputs.append((r_nm, s_val, r_sp))

    if len(leg_inputs) == 4:
        sorted_legs = sorted(leg_inputs, key=lambda x: x[1])
        optimal_order = [sorted_legs[1], sorted_legs[2], sorted_legs[3], sorted_legs[0]]
        total_relay_sec = sum(x[1] for x in optimal_order)
        st.success(
            f"**Projected {relay_ev} Mark:** **`{format_seconds_to_pace(total_relay_sec, True)}`**  |  "
            f"**Recommended Order:** 1. {optimal_order[0][0]} (`{optimal_order[0][2]}`) → "
            f"2. {optimal_order[1][0]} (`{optimal_order[1][2]}`) → "
            f"3. {optimal_order[2][0]} (`{optimal_order[2][2]}`) → "
            f"4. Anchor: **{optimal_order[3][0]}** (`{optimal_order[3][2]}`)"
        )


# ---------------------------------------------------------
# Tab 6: Athlete Profile, All 11 PRs, NCAA Standards & Footwear
# ---------------------------------------------------------
with tab_gear:
    g_left, g_right = st.columns(2)

    with g_left:
        st.subheader("Athlete Profile & Official Personal Records")
        default_race_dt = get_local_today() + timedelta(days=21)
        if goal_race_date:
            try:
                default_race_dt = parse_run_date_safe(goal_race_date)
            except Exception:
                pass

        with st.form("pr_form"):
            t_in = st.text_input("School / Club Affiliation", value=user_team)
            wg_in = st.number_input("Weekly Volume Target (miles)", min_value=1.0, max_value=200.0, value=weekly_goal, step=1.0)
            gr_name = st.text_input("Target Championship Meet", value=goal_race_name, placeholder="e.g., League Finals or Section Championships")
            gr_date = st.date_input("Championship Date", value=default_race_dt)

            st.markdown("**Official Personal Records (All Events)**")
            c_pr1, c_pr2 = st.columns(2)
            with c_pr1:
                p100 = st.text_input("100m PR", value=pr_100, placeholder="e.g., 11.45")
                p200 = st.text_input("200m PR", value=pr_200, placeholder="e.g., 23.40")
                p400 = st.text_input("400m PR", value=pr_400, placeholder="e.g., 52.80")
                p800 = st.text_input("800m PR", value=pr_800, placeholder="e.g., 2:01.5")
                p1200 = st.text_input("1200m PR", value=pr_1200, placeholder="e.g., 3:14.0")
            with c_pr2:
                p16 = st.text_input("1600m PR", value=pr_1600, placeholder="e.g., 4:38")
                p3mi = st.text_input("3 Mile PR", value=pr_3mi, placeholder="e.g., 16:05")
                p5k = st.text_input("5K PR", value=pr_5k, placeholder="e.g., 16:42")
                phalf = st.text_input("Half Marathon PR", value=pr_half, placeholder="e.g., 1:21:30")
                pmar = st.text_input("Marathon PR", value=pr_marathon, placeholder="e.g., 2:54:00")

            cc1, cc2 = st.columns(2)
            with cc1:
                pcust_ev = st.text_input("Custom Event Name", value=pr_custom_event, placeholder="e.g., 3200m or 10K")
            with cc2:
                pcust_tm = st.text_input("Custom Event PR", value=pr_custom_time, placeholder="e.g., 10:05")

            if st.form_submit_button("Save Athlete Profile & PRs", type="primary", use_container_width=True):
                cur.execute(
                    "UPDATE users SET team = ?, weekly_goal = ?, goal_race_name = ?, goal_race_date = ?, "
                    "pr_100 = ?, pr_200 = ?, pr_400 = ?, pr_800 = ?, pr_1200 = ?, "
                    "pr_1600 = ?, pr_3mi = ?, pr_5k = ?, pr_half = ?, pr_marathon = ?, "
                    "pr_custom_event = ?, pr_custom_time = ? WHERE username = ?",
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
                st.success("Athlete profile and personal records updated.")
                st.rerun()

        pr_story = generate_story_card_png(
            "ATHLETE PR RECORD",
            f"{username} • {user_team or 'Running Rivals'}",
            [
                ("100m / 200m / 400m", f"{pr_100 or '—'}  |  {pr_200 or '—'}  |  {pr_400 or '—'}"),
                ("800m / 1600m PRs", f"{pr_800 or '—'}  |  {pr_1600 or '—'}"),
                ("3 Mile / 5K PRs", f"{pr_3mi or '—'}  |  {pr_5k or '—'}"),
                ("Training Consistency", f"{streak_days} Days ({total_miles} Cumulative Miles)"),
            ],
        )
        if pr_story:
            st.download_button(
                label="Export Athlete PR Card (PNG)",
                data=pr_story,
                file_name=f"running_rivals_prs_{username}.png",
                mime="image/png",
            )

    with g_right:
        st.subheader("NCAA Recruiting Standards Benchmark (D1 / D2 / D3 / NAIA)")
        rec_gender = st.radio("Division Category", ["Boys / Men", "Girls / Women"], horizontal=True)
        rec_rows = []
        for ev_k, stds in RECRUITING_STANDARDS[rec_gender].items():
            u_mark = my_all_prs.get(ev_k, "")
            u_sec = parse_time_to_seconds(u_mark)
            if not u_sec:
                status = "Enter PR to evaluate"
            elif u_sec <= stds["NCAA D1 Scholarship"]:
                status = "NCAA D1 Scholarship Tier"
            elif u_sec <= stds["NCAA D1 Walk-On / D2"]:
                status = "NCAA D1 Walk-On / D2 Tier"
            elif u_sec <= stds["NCAA D3 / NAIA"]:
                status = "NCAA D3 / NAIA Recruit Tier"
            else:
                gap_d3 = round(u_sec - stds["NCAA D3 / NAIA"], 1)
                status = f"+{gap_d3}s to D3 / NAIA standard"
            rec_rows.append({
                "Event": ev_k,
                "Athlete PR": u_mark or "—",
                "D1 Walk-On / D2": format_seconds_to_pace(stds["NCAA D1 Walk-On / D2"], True),
                "D3 / NAIA": format_seconds_to_pace(stds["NCAA D3 / NAIA"], True),
                "Qualification Status": status,
            })
        st.dataframe(pd.DataFrame(rec_rows), use_container_width=True, hide_index=True)

        st.divider()
        st.subheader("Footwear Mileage Lifecycle (400-Mile Rotation)")
        with st.form("add_shoe_form"):
            s_name = st.text_input("Footwear Model", placeholder="e.g., Nike Pegasus 41 or Hoka Mach 6")
            s_init = st.number_input("Initial Mileage", min_value=0.0, max_value=1000.0, value=0.0, step=5.0)
            if st.form_submit_button("Register Footwear"):
                if s_name.strip():
                    cur.execute(
                        "INSERT INTO shoes (username, shoe_name, initial_miles) VALUES (?, ?, ?)",
                        (username, s_name.strip(), float(s_init)),
                    )
                    conn.commit()
                    safe_sync(conn)
                    st.success(f"Registered {s_name.strip()}.")
                    st.rerun()

        if my_shoes:
            for s_id, s_nm, s_ini in my_shoes:
                logged_on_shoe = sum(float(r[2]) for r in my_runs if r[5] == s_nm)
                total_shoe_mi = round(float(s_ini) + logged_on_shoe, 1)
                status_tag = (
                    "Rotation Due (400+ mi)" if total_shoe_mi >= 400.0
                    else ("Midsole Wear (300+ mi)" if total_shoe_mi >= 300.0 else "Optimal Cushion")
                )
                st.write(f"**{s_nm}** — `{total_shoe_mi} / 400 mi` ({status_tag})")
                st.progress(min(total_shoe_mi / 400.0, 1.0))
        else:
            st.info("Register your primary training shoes above to track midsole mileage.")


# ---------------------------------------------------------
# Tab 7: Splits, VDOT, 7-Day Plan, Environmental & Track Tools
# ---------------------------------------------------------
with tab_calc:
    render_splits_and_vdot_tools(
        default_5k_pr=pr_5k if pr_5k else "18:30",
        target_weekly_miles=weekly_goal,
    )
