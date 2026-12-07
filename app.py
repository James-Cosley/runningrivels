import hashlib
import io
import json
import math
import os
import random
import re
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
import libsql_experimental as libsql
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components
import pathlib
import streamlit as st

def _patch_streamlit_index_html():
    try:
        idx = pathlib.Path(st.__file__).parent / "static" / "index.html"
        html = idx.read_text(encoding="utf-8")
        if "<title>Streamlit</title>" in html:
            html = html.replace(
                "<title>Streamlit</title>",
                "<title>Running Rivals | Find Your Rival &amp; Free Running Tracker</title>",
            )
            seo_head = (
                '<meta name="description" content="Running Rivals: Find your running rival with AI, '
                'track daily mileage, challenge runners across schools, and convert any Athletic.net race." />\n'
                '<link rel="canonical" href="https://www.runningrivels.com/" />\n'
                "</head>"
            )
            html = html.replace("</head>", seo_head)

            old_noscript = (
                "Reading this without a browser? A Streamlit app can also offer its\n"
                "        contents and interactions as JSON over HTTP, the recommended way for AI\n"
                "        agents and other programs to use it without a browser. This page is an\n"
                "        empty shell until JavaScript renders the app's content into it."
            )
            new_noscript = (
                "Running Rivals is a free running tracker and cross-team rivalry platform. "
                "Find your closest running rival by race PRs, log daily mileage, compare 100m to 5K times, "
                "and convert any Athletic.net cross country or track race."
            )
            if old_noscript in html:
                html = html.replace(old_noscript, new_noscript)

            idx.write_text(html, encoding="utf-8")
    except Exception:
        pass

_patch_streamlit_index_html()
try:
    from PIL import Image, ImageDraw, ImageFont
    HAS_PIL = True
except ImportError:
    HAS_PIL = False

# Front-loaded SEO title for Google Search
st.set_page_config(
    page_title="Running Rivals | Find Your Rival, Free Running Tracker & Athletic.net Converter",
    page_icon="🏃",
    layout="wide",
    menu_items={
        "About": "Running Rivals — Find your running rival, free mileage tracker, cross-team rivalry challenges, AI Athletic.net course converter, and VDOT pace calculator."
    },
)


# ---------------------------------------------------------
# SEO Metadata, OpenGraph & Schema.org JSON-LD Injector
# ---------------------------------------------------------
def inject_seo_metadata():
    canonical_url = os.environ.get("CANONICAL_URL", "https://runningrivels.com").strip().rstrip("/")
    schema_json = {
        "@context": "https://schema.org",
        "@type": "WebApplication",
        "name": "Running Rivals",
        "alternateName": ["Running Rivals Tracker", "RunningRivels"],
        "url": canonical_url,
        "applicationCategory": "SportsApplication",
        "operatingSystem": "Web, iOS, Android",
        "offers": {"@type": "Offer", "price": "0", "priceCurrency": "USD"},
        "description": (
            "Running Rivals is a free running tracker and cross-team rivalry platform featuring "
            "AI rival matchmaking by race PRs, an AI Athletic.net course-to-course converter, "
            "100m vs 1600m event equalizer, VDOT pace calculator, and NCAA recruiting standards."
        ),
        "featureList": [
            "AI Rival Matchmaker & Virtual Rivals by race PRs",
            "Running mileage and streak tracker",
            "Cross-team head-to-head running rivalries",
            "AI Athletic.net course-to-course time converter",
            "100m sprinter vs 1600m and 5K performance equalizer",
            "Positive, even, and negative race split calculator",
            "NCAA D1, D2, D3, and NAIA recruiting standards checker",
        ],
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
          setMeta('name', 'description', 'Running Rivals: Find your running rival with AI, track daily mileage, challenge rivals across schools, and convert any Athletic.net race.');
          setMeta('name', 'robots', 'index, follow');
          setMeta('property', 'og:title', 'Running Rivals | Find Your Rival & Free Running Tracker');
          setMeta('property', 'og:description', 'Find your closest running rival by race PRs, track your daily mileage, and challenge runners across schools.');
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
# Timezone-Safe Date Helpers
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
# Database & Schema Migration Helpers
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
            surface TEXT DEFAULT 'Road'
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
        "ALTER TABLE users ADD COLUMN pr_400 TEXT DEFAULT ''",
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
        badges.append("👟 First Stride")
    if streak_days >= 7:
        badges.append("🔥 7-Day Streak")
    if streak_days >= 30:
        badges.append("⚡ 30-Day Iron Streak")
    if total_miles >= 50:
        badges.append("🥉 50-Mile Club")
    if total_miles >= 100:
        badges.append("🥈 100-Mile Club")
    if total_miles >= 250:
        badges.append("🥇 250-Mile Season")
    if total_miles >= 500:
        badges.append("👑 500-Mile Legend")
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
    mins = int(sec // 60)
    rem = sec % 60
    if include_hundredths:
        return f"{mins}:{rem:05.2f}" if mins > 0 else f"{rem:.2f}s"
    whole_sec = int(round(rem))
    if whole_sec == 60:
        mins += 1
        whole_sec = 0
    return f"{mins}:{whole_sec:02d}"


# ---------------------------------------------------------
# AI-Powered Athletic.net Course-to-Course Auto-Converter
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
    "Flat Track 3200m (2 Mile)": {"dist_mi": 1.98839, "factor": 0.6190},
    "Flat Track 1600m (1 Mile)": {"dist_mi": 0.99419, "factor": 0.2920},
}


def ai_convert_athletic_net_courses(race_a_query: str, race_b_query: str, time_a_str: str, time_a_sec: float):
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()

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
                        "explanation": "Calibrated using official Athletic.net course-rating benchmarks.",
                        "sample_comparisons": [],
                        "source": "Built-in Athletic.net Benchmark",
                    }

    if api_key:
        prompt = f"""You are a cross country and track statistician using Athletic.net data.
A runner ran {time_a_str} ({time_a_sec:.2f} seconds) at "{race_a_query}".
Convert this exact performance to an equivalent finish time at "{race_b_query}".

Use Athletic.net course distances, course records, terrain/elevation profiles, and real high school / college athlete results who ran both courses to determine the exact conversion multiplier (time_B / time_A).

Respond ONLY with valid JSON (no markdown fences) matching this exact schema:
{{
  "race_a_resolved": "Full official race/course name on Athletic.net",
  "race_b_resolved": "Full official race/course name on Athletic.net",
  "dist_a": "e.g. 3.00 miles or 5000m",
  "dist_b": "e.g. 2.93 miles or 5000m",
  "multiplier": 1.0683,
  "converted_seconds": 993.5,
  "explanation": "2-sentence explanation referencing course distance, hills/terrain, and Athletic.net top-50 median comparison.",
  "sample_comparisons": [
    {{"athlete_or_tier": "Top 10 Varsity Boys Median", "race_a_mark": "14:20", "race_b_mark": "15:18"}},
    {{"athlete_or_tier": "Top 50 Varsity Boys Median", "race_a_mark": "15:05", "race_b_mark": "16:07"}},
    {{"athlete_or_tier": "Top 50 Varsity Girls Median", "race_a_mark": "17:30", "race_b_mark": "18:42"}}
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
                "explanation": parsed.get("explanation", "AI-calibrated from Athletic.net course records and athlete splits."),
                "sample_comparisons": parsed.get("sample_comparisons", []),
                "source": "Gemini AI + Athletic.net Search",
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
            if "3200" in ql and "3200" in k.lower():
                return k, v
            if "1600" in ql and "1600" in k.lower():
                return k, v
        return q, {"dist_mi": 3.10686, "factor": 1.0050}

    res_a, info_a = match_builtin_fuzzy(race_a_query)
    res_b, info_b = match_builtin_fuzzy(race_b_query)
    mult = info_b["factor"] / info_a["factor"]
    note_extra = (
        "Add `GEMINI_API_KEY` to your environment variables for live AI web-search calibration across every local high school course on Athletic.net."
        if not api_key else "Calibrated using Athletic.net baseline course ratings."
    )
    return {
        "converted_sec": time_a_sec * mult,
        "multiplier": mult,
        "race_a_resolved": res_a,
        "race_b_resolved": res_b,
        "dist_a": f"{info_a['dist_mi']:.2f} mi",
        "dist_b": f"{info_b['dist_mi']:.2f} mi",
        "explanation": note_extra,
        "sample_comparisons": [],
        "source": "Built-in Course Rating Engine",
    }


# ---------------------------------------------------------
# Cross-Event Performance Equalizer (100m Sprinter vs 1600m/5K)
# ---------------------------------------------------------
EVENT_BENCHMARKS = {
    "100m": {"meters": 100.0, "elite_sec": 9.80, "dev_sec": 13.80},
    "200m": {"meters": 200.0, "elite_sec": 19.80, "dev_sec": 28.50},
    "400m": {"meters": 400.0, "elite_sec": 44.00, "dev_sec": 65.00},
    "800m": {"meters": 800.0, "elite_sec": 102.00, "dev_sec": 160.00},
    "1600m (1 Mile)": {"meters": 1609.34, "elite_sec": 225.00, "dev_sec": 365.00},
    "3200m (2 Mile)": {"meters": 3218.69, "elite_sec": 485.00, "dev_sec": 800.00},
    "5000m (5K XC)": {"meters": 5000.0, "elite_sec": 775.00, "dev_sec": 1320.00},
}


def compute_cross_event_points(event_name: str, time_sec: float) -> float:
    ref = EVENT_BENCHMARKS[event_name]
    elite = ref["elite_sec"]
    dev = ref["dev_sec"]
    ratio = math.sqrt(0.5)
    zero_sec = (dev - ratio * elite) / (1.0 - ratio)
    if time_sec >= zero_sec:
        return 0.0
    pts = 1000.0 * (((zero_sec - time_sec) / (zero_sec - elite)) ** 2)
    return round(max(pts, 0.0), 1)


def convert_points_to_event_seconds(points: float, target_event: str) -> float:
    ref = EVENT_BENCHMARKS[target_event]
    elite = ref["elite_sec"]
    dev = ref["dev_sec"]
    ratio = math.sqrt(0.5)
    zero_sec = (dev - ratio * elite) / (1.0 - ratio)
    if points <= 0:
        return zero_sec
    frac = math.sqrt(points / 1000.0)
    return zero_sec - frac * (zero_sec - elite)


# ---------------------------------------------------------
# AI Virtual Rival Generator, Activity Simulator & Taunt Engine
# ---------------------------------------------------------
AI_RIVAL_PROFILES = [
    ("Liam Vance", "Oakridge Track Club"),
    ("Maya Lin", "Canyon Crest XC"),
    ("Devon Brooks", "Westview Harriers"),
    ("Sofia Reyes", "Pacific Striders"),
    ("Caleb Mercer", "Sierra Foothill XC"),
    ("Elena Novak", "Northwood Distance"),
    ("Jordan Hayes", "Valley Vista Track"),
    ("Tessa Sterling", "Coastal Prep XC"),
]


def build_virtual_ai_rival_payload(my_prs: dict, my_week_miles: float, seed_hint: str = ""):
    """
    Creates a realistic AI rival matched to the user's speed and mileage
    even when no other humans have signed up on the website yet.
    """
    event_map = [
        ("100m", "100m"),
        ("400m", "400m"),
        ("1600m", "1600m (1 Mile)"),
        ("3200m", "3200m (2 Mile)"),
        ("5K", "5000m (5K XC)"),
    ]
    pts_list = []
    primary_ev = "1600m"
    primary_val = "4:55"
    for short_k, bench_k in event_map:
        s = parse_time_to_seconds(my_prs.get(short_k, ""))
        if s:
            pts_list.append(compute_cross_event_points(bench_k, s))
            primary_ev = short_k
            primary_val = my_prs[short_k]

    base_pts = (sum(pts_list) / len(pts_list)) if pts_list else 430.0
    rng = random.Random(f"{seed_hint}:{primary_ev}:{primary_val}:{round(my_week_miles, 1)}")
    ai_name, ai_team = rng.choice(AI_RIVAL_PROFILES)

    rival_pts = max(80.0, min(960.0, base_pts + rng.uniform(-7.0, 9.0)))

    prs_out = {}
    for short_k, bench_k in event_map:
        eq_s = convert_points_to_event_seconds(rival_pts, bench_k)
        if short_k in ("100m", "400m"):
            prs_out[short_k] = f"{eq_s:.2f}" if eq_s < 60 else format_seconds_to_pace(eq_s, True)
        else:
            prs_out[short_k] = format_seconds_to_pace(eq_s)

    target_wk = round(max(my_week_miles, 14.0) + rng.uniform(-1.5, 2.5), 1)
    reason = (
        f"AI-calibrated rival (**{round(rival_pts)} fitness pts**): runs `{prs_out[primary_ev]}` in the **{primary_ev}** "
        f"(right next to your `{primary_val}`) and averages ~`{target_wk} mi/wk`."
    )
    return {
        "username": f"{ai_name} [AI]",
        "team": f"{ai_team} (AI Rival)",
        "reason": reason,
        "week_miles": target_wk,
        "total_miles": round(target_wk * 6.5, 1),
        "prs": prs_out,
        "is_ai": True,
    }


def ensure_virtual_ai_rival_in_db(conn, cur, username: str, my_prs: dict, my_week_miles: float):
    """
    Persists a generated AI rival into the database so the user can lock them in,
    compare PRs, see weekly mileage battles, and receive live AI taunts.
    """
    payload = build_virtual_ai_rival_payload(my_prs, my_week_miles, seed_hint=username)
    ai_user = payload["username"]
    cur.execute("SELECT username FROM users WHERE username = ?", (ai_user,))
    if not cur.fetchone():
        cur.execute(
            "INSERT INTO users (username, password_hash, team, pr_100, pr_400, pr_1600, pr_3200, pr_5k, weekly_goal, is_ai_rival) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)",
            (
                ai_user,
                hash_password("ai-rival-bot-system"),
                payload["team"],
                payload["prs"]["100m"],
                payload["prs"]["400m"],
                payload["prs"]["1600m"],
                payload["prs"]["3200m"],
                payload["prs"]["5K"],
                payload["week_miles"],
            ),
        )
    else:
        cur.execute(
            "UPDATE users SET pr_100 = ?, pr_400 = ?, pr_1600 = ?, pr_3200 = ?, pr_5k = ?, weekly_goal = ? WHERE username = ?",
            (
                payload["prs"]["100m"],
                payload["prs"]["400m"],
                payload["prs"]["1600m"],
                payload["prs"]["3200m"],
                payload["prs"]["5K"],
                payload["week_miles"],
                ai_user,
            ),
        )

    sync_ai_rival_weekly_runs(cur, ai_user, my_week_miles)
    conn.commit()
    safe_sync(conn)
    return payload


def sync_ai_rival_weekly_runs(cur, ai_rival_username: str, user_week_miles: float):
    """
    Keeps an AI rival active during the current week so the head-to-head mileage
    tug-of-war stays close and competitive.
    """
    cur.execute("SELECT is_ai_rival, weekly_goal FROM users WHERE username = ?", (ai_rival_username,))
    row = cur.fetchone()
    if not row or int(row[0] or 0) != 1:
        return

    today_dt = get_local_today()
    wk_start = get_week_start(today_dt)
    days_elapsed = (today_dt - wk_start).days + 1
    base_goal = max(float(row[1] or 20.0), user_week_miles + 1.5, 14.0)
    expected_ai_mi = round((base_goal * (days_elapsed / 7.0)), 1)

    cur.execute("SELECT run_date, miles FROM runs WHERE username = ?", (ai_rival_username,))
    existing = cur.fetchall()
    curr_ai_wk = round(sum(float(x[1]) for x in existing if parse_run_date_safe(x[0]) >= wk_start), 1)

    if curr_ai_wk < expected_ai_mi - 0.5:
        add_mi = round(expected_ai_mi - curr_ai_wk, 1)
        if add_mi >= 1.0:
            est_min = round(add_mi * 7.2, 1)
            cur.execute(
                "INSERT INTO runs (username, run_date, miles, minutes, notes, surface, rpe) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    ai_rival_username,
                    str(today_dt),
                    add_mi,
                    est_min,
                    "AI Rival Tempo & Aerobic Miles",
                    "Road",
                    6,
                ),
            )


def generate_ai_rival_taunt(
    rival_name: str,
    user_name: str,
    user_wk_mi: float,
    rival_wk_mi: float,
    my_prs: dict,
    riv_prs: dict,
) -> str:
    """
    Generates a punchy, competitive track & cross country taunt from the user's rival.
    Uses Gemini API when available and falls back to smart dynamic taunts.
    """
    diff = round(rival_wk_mi - user_wk_mi, 1)
    shared_ev = ""
    my_mark = ""
    riv_mark = ""
    for ev in ["1600m", "5K", "3200m", "400m", "100m"]:
        if my_prs.get(ev) and riv_prs.get(ev):
            shared_ev = ev
            my_mark = my_prs[ev]
            riv_mark = riv_prs[ev]
            break

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if api_key:
        prompt = (
            f"You are {rival_name}, a competitive high school/college track and cross country rival to {user_name}. "
            f"Write ONE short, witty, motivating sports trash-talk taunt (max 22 words, PG-rated, no hashtags). "
            f"Context: {rival_name} has {rival_wk_mi} miles this week vs {user_name}'s {user_wk_mi} miles. "
            + (f"{rival_name}'s {shared_ev} PR is {riv_mark} vs {user_name}'s {my_mark}." if shared_ev else "")
        )
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.85, "maxOutputTokens": 60},
        }
        try:
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=8) as resp:
                raw_json = json.loads(resp.read().decode("utf-8"))
            txt = raw_json["candidates"][0]["content"]["parts"][0]["text"].strip().strip('"')
            if txt:
                return txt
        except Exception:
            pass

    if diff > 0:
        pool = [
            f"I'm already +{diff} miles ahead of you this week, {user_name}. Are you taking the week off or lacing up?",
            f"{rival_wk_mi} miles on the board already—keep blinking and you'll only see my spikes at the finish line.",
            f"You're trailing by {diff} miles, {user_name}. Easy days don't win league finals!",
        ]
    elif diff < 0:
        pool = [
            f"Enjoy that {abs(diff)}-mile lead while it lasts, {user_name}—my long run tomorrow is wiping it out.",
            f"Cute mileage lead ({user_wk_mi} mi), {user_name}. Let's see if your legs hold up on race day.",
            f"You're only ahead by {abs(diff)} miles because I'm tapering to drop you on the final lap.",
        ]
    else:
        pool = [
            f"Tied at {user_wk_mi} miles each—first one to skip a run this week owes the other post-race burritos.",
            f"Dead even right now, {user_name}. Let's see who actually puts in the work today.",
        ]

    if shared_ev:
        pool.append(
            f"My {riv_mark} in the {shared_ev} says your {my_mark} won't hold up when the bell lap hits, {user_name}."
        )
    return random.choice(pool)


def maybe_deliver_automatic_rival_taunt(conn, cur, username: str, rival_name: str, user_wk_mi: float, rival_wk_mi: float, my_prs: dict, riv_prs: dict):
    """
    Ensures the user's locked rival automatically sends a fresh taunt today if they haven't yet.
    """
    if not rival_name:
        return
    today_prefix = get_local_now().strftime("%Y-%m-%d")
    cur.execute(
        "SELECT id FROM nudges WHERE sender = ? AND receiver = ? AND created_at LIKE ?",
        (rival_name, username, f"{today_prefix}%"),
    )
    if cur.fetchone():
        return
    taunt_txt = generate_ai_rival_taunt(rival_name, username, user_wk_mi, rival_wk_mi, my_prs, riv_prs)
    cur.execute(
        "INSERT INTO nudges (sender, receiver, message, created_at) VALUES (?, ?, ?, ?)",
        (rival_name, username, f"🔥 RIVAL TAUNT: {taunt_txt}", get_local_now().strftime("%Y-%m-%d %H:%M")),
    )
    conn.commit()
    safe_sync(conn)


# ---------------------------------------------------------
# AI Rival Matchmaker (Matches Real Runners OR Creates AI Rival)
# ---------------------------------------------------------
def ai_find_best_rival_match(cur, exclude_username: str, my_prs: dict, my_week_miles: float, conn=None):
    """
    Compares saved or guest race PRs against every real runner in the database.
    If no real runner is available (or none has close PRs), automatically creates
    a matched AI Virtual Rival so the user always has someone to compete against!
    """
    if exclude_username:
        cur.execute(
            "SELECT username, team, pr_100, pr_400, pr_1600, pr_3200, pr_5k, COALESCE(is_ai_rival, 0) "
            "FROM users WHERE username != ?",
            (exclude_username,),
        )
    else:
        cur.execute(
            "SELECT username, team, pr_100, pr_400, pr_1600, pr_3200, pr_5k, COALESCE(is_ai_rival, 0) FROM users"
        )
    candidates = cur.fetchall()

    event_map = [
        ("100m", "100m"),
        ("400m", "400m"),
        ("1600m", "1600m (1 Mile)"),
        ("3200m", "3200m (2 Mile)"),
        ("5K", "5000m (5K XC)"),
    ]

    my_secs = {}
    my_pts = {}
    for short_k, bench_k in event_map:
        s = parse_time_to_seconds(my_prs.get(short_k, ""))
        if s:
            my_secs[short_k] = s
            my_pts[short_k] = compute_cross_event_points(bench_k, s)

    my_avg_pts = (sum(my_pts.values()) / len(my_pts)) if my_pts else None

    best_match = None
    best_penalty = float("inf")
    wk_start = get_week_start()

    for c_user, c_team, c_100, c_400, c_1600, c_3200, c_5k, c_is_ai in candidates:
        c_raw = {"100m": c_100, "400m": c_400, "1600m": c_1600, "3200m": c_3200, "5K": c_5k}
        c_secs = {}
        c_pts = {}
        for short_k, bench_k in event_map:
            s = parse_time_to_seconds(c_raw.get(short_k, ""))
            if s:
                c_secs[short_k] = s
                c_pts[short_k] = compute_cross_event_points(bench_k, s)

        cur.execute("SELECT run_date, miles FROM runs WHERE username = ?", (c_user,))
        c_runs = cur.fetchall()
        c_wk = round(sum(float(x[1]) for x in c_runs if parse_run_date_safe(x[0]) >= wk_start), 1)
        c_tot = round(sum(float(x[1]) for x in c_runs), 1)

        shared_events = [k for k in my_secs if k in c_secs]
        if shared_events:
            diffs = []
            for k in shared_events:
                pct_diff = abs(my_secs[k] - c_secs[k]) / max(my_secs[k], 1.0)
                sec_diff = abs(my_secs[k] - c_secs[k])
                diffs.append((pct_diff, sec_diff, k))
            diffs.sort(key=lambda x: x[0])
            closest_pct, closest_sec, best_ev = diffs[0]
            if closest_pct > 0.15:
                continue
            penalty = closest_pct * 100.0
            reason = (
                f"Matched on **{best_ev} PR**: your `{my_prs[best_ev]}` vs. **{c_user}'s** `{c_raw[best_ev]}` "
                f"(only **{closest_sec:.1f}s** apart!)"
            )
        elif my_avg_pts is not None and c_pts:
            c_avg_pts = sum(c_pts.values()) / len(c_pts)
            pts_gap = abs(my_avg_pts - c_avg_pts)
            if pts_gap > 90.0:
                continue
            penalty = 100.0 + pts_gap
            my_best_ev = next(iter(my_pts.keys()))
            c_best_ev = next(iter(c_pts.keys()))
            reason = (
                f"Cross-event fitness match (**{round(my_avg_pts)} pts** vs. **{round(c_avg_pts)} pts**): "
                f"your `{my_prs[my_best_ev]}` {my_best_ev} equals `{c_raw[c_best_ev]}` {c_best_ev}."
            )
        elif my_avg_pts is None and int(c_is_ai or 0) == 0:
            mi_gap = abs(my_week_miles - c_wk)
            penalty = 1000.0 + mi_gap
            reason = (
                f"Active runner on **{c_team or 'Open Crew'}** (`{c_wk} mi` this week, `{c_tot} mi` lifetime)."
            )
        else:
            continue

        if penalty < best_penalty:
            best_penalty = penalty
            best_match = {
                "username": c_user,
                "team": c_team or "Independent",
                "reason": reason,
                "week_miles": c_wk,
                "total_miles": c_tot,
                "prs": c_raw,
                "is_ai": bool(c_is_ai),
            }

    if best_match is None:
        if conn is not None:
            return ensure_virtual_ai_rival_in_db(conn, cur, exclude_username or "guest", my_prs, my_week_miles)
        return build_virtual_ai_rival_payload(my_prs, my_week_miles, seed_hint=exclude_username or "guest")

    return best_match


# ---------------------------------------------------------
# College Recruiting Standards Checker (NCAA D1 / D2 / D3 / NAIA)
# ---------------------------------------------------------
RECRUITING_STANDARDS = {
    "Boys / Men": {
        "100m": {"NCAA D1 Scholarship": 10.55, "NCAA D1 Walk-On / D2": 10.85, "NCAA D3 / NAIA": 11.25},
        "400m": {"NCAA D1 Scholarship": 47.50, "NCAA D1 Walk-On / D2": 49.20, "NCAA D3 / NAIA": 51.50},
        "1600m (1 Mile)": {"NCAA D1 Scholarship": 252.0, "NCAA D1 Walk-On / D2": 262.0, "NCAA D3 / NAIA": 276.0},
        "3200m (2 Mile)": {"NCAA D1 Scholarship": 545.0, "NCAA D1 Walk-On / D2": 568.0, "NCAA D3 / NAIA": 605.0},
        "5K Cross Country": {"NCAA D1 Scholarship": 915.0, "NCAA D1 Walk-On / D2": 955.0, "NCAA D3 / NAIA": 1015.0},
    },
    "Girls / Women": {
        "100m": {"NCAA D1 Scholarship": 11.75, "NCAA D1 Walk-On / D2": 12.15, "NCAA D3 / NAIA": 12.75},
        "400m": {"NCAA D1 Scholarship": 55.20, "NCAA D1 Walk-On / D2": 57.80, "NCAA D3 / NAIA": 61.50},
        "1600m (1 Mile)": {"NCAA D1 Scholarship": 295.0, "NCAA D1 Walk-On / D2": 310.0, "NCAA D3 / NAIA": 332.0},
        "3200m (2 Mile)": {"NCAA D1 Scholarship": 635.0, "NCAA D1 Walk-On / D2": 670.0, "NCAA D3 / NAIA": 725.0},
        "5K Cross Country": {"NCAA D1 Scholarship": 1070.0, "NCAA D1 Walk-On / D2": 1130.0, "NCAA D3 / NAIA": 1220.0},
    },
}


# ---------------------------------------------------------
# Positive / Even / Negative Split Generator (Every Race)
# ---------------------------------------------------------
ALL_RACE_DISTANCES = {
    "400m": 400.0,
    "800m": 800.0,
    "1500m": 1500.0,
    "1600m (1 Mile)": 1600.0,
    "3000m": 3000.0,
    "3200m (2 Mile)": 3200.0,
    "5000m (5K)": 5000.0,
    "8000m (8K XC)": 8000.0,
    "10000m (10K)": 10000.0,
    "Half Marathon (13.1 mi)": 21097.5,
    "Marathon (26.2 mi)": 42195.0,
}


def build_split_strategy_table(
    total_meters: float,
    total_seconds: float,
    strategy: str,
    shift_pct: float,
):
    if total_meters <= 5000.0:
        unit_meters = 400.0
        unit_label = "Lap"
    else:
        unit_meters = 1609.344
        unit_label = "Mile"

    num_full = int(total_meters // unit_meters)
    rem_meters = total_meters - (num_full * unit_meters)

    segments = [
        (f"{unit_label} {i + 1} ({int(round((i + 1) * unit_meters))}m)" if unit_label == "Lap" else f"Mile {i + 1}", unit_meters)
        for i in range(num_full)
    ]
    if rem_meters > 10.0:
        if unit_label == "Lap":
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
    img = Image.new("RGB", (1080, 1920), color=(11, 19, 43))
    draw = ImageDraw.Draw(img)

    try:
        font_lg = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 64)
        font_md = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 44)
        font_sm = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 34)
    except Exception:
        font_lg = ImageFont.load_default()
        font_md = ImageFont.load_default()
        font_sm = ImageFont.load_default()

    draw.rectangle([60, 120, 1020, 320], fill=(28, 37, 65), outline=(56, 189, 248), width=4)
    draw.text((100, 155), title, fill=(248, 250, 252), font=font_lg)
    draw.text((100, 240), subtitle, fill=(56, 189, 248), font=font_sm)

    y = 400
    for label, val in rows:
        draw.rounded_rectangle([60, y, 1020, y + 185], radius=24, fill=(28, 37, 65))
        draw.text((100, y + 32), label, fill=(148, 163, 184), font=font_sm)
        draw.text((100, y + 92), val, fill=(248, 250, 252), font=font_md)
        y += 225

    draw.text((280, 1780), "runningrivels.com", fill=(56, 189, 248), font=font_md)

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
    low, high = 1.0, 240.0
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
# GPX File Parser with Elevation Gain, GAP, Splits & Privacy Trim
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
        return f"Course Match #{len(matches) + 1}: {diff_sec}s faster than your {prev[1]} run on this route!"
    elif diff_sec < 0:
        return f"Course Match #{len(matches) + 1}: {abs(diff_sec)}s slower than your {prev[1]} run on this route."
    return f"Course Match #{len(matches) + 1}: Exact tie with your {prev[1]} effort!"


# ---------------------------------------------------------
# Reusable Help Popover Center
# ---------------------------------------------------------
def render_help_center(webhook_url: str = ""):
    with st.popover("❓ Help & Watch Setup", use_container_width=False):
        st.markdown("### Running Rivals Help Center")
        h_watch, h_shortcut, h_anet, h_rival = st.tabs([
            "⌚ Apple Watch",
            "📱 Free Shortcut",
            "🤖 AI Course Converter",
            "⚔️ Cross-Team Rivals",
        ])

        with h_watch:
            st.markdown("**Automatic Sync via Health Auto Export**")
            st.markdown(
                "1. Copy your personal **Webhook Sync URL** on the **Log / Import Run** tab.\n"
                "2. Install **Health Auto Export** on iPhone and grant **Workouts** read permission.\n"
                "3. Open **Automations → + → REST API** and set:\n"
                "   - **URL:** Your personal Webhook URL\n"
                "   - **Method:** `POST`\n"
                "   - **Data Type:** `Workouts`\n"
                "   - **Export Format:** `JSON` (**Version `v2`**)\n"
                "   - **Date Range:** `Today` or `Since Last Sync`\n"
                "4. Tap **Manual Export** once to test."
            )
            if webhook_url:
                st.code(webhook_url, language="text")

        with h_shortcut:
            st.markdown("**100% Free iOS Apple Shortcut Auto-Sync**")
            st.markdown(
                "1. Open the built-in **Shortcuts** app on iPhone → tap **+**.\n"
                "2. Add **Find Health Samples**: Type = `Workouts`, Sort = `Start Date (Latest First)`, Limit = `1`.\n"
                "3. Add **Get Contents of URL**:\n"
                "   - **URL:** Paste your Webhook URL\n"
                "   - **Method:** `POST` | **Request Body:** `JSON`\n"
                "   - Keys: `miles` (Distance), `minutes` (Duration), `date` (Start Date `YYYY-MM-DD`).\n"
                "4. In **Automation**, trigger this shortcut whenever the **Fitness** app closes."
            )

        with h_anet:
            st.markdown("**AI Auto-Converter for Any Race on Athletic.net**")
            st.markdown(
                "1. Open the **⚖️ Course & Event Converter** tab.\n"
                "2. Type any two race or course names (e.g., `Woodbridge XC` and `Mt. SAC`).\n"
                "3. Click **🤖 Convert Automatically with AI**—no copy-pasting needed."
            )

        with h_rival:
            st.markdown("**AI Rivals, Taunts & Cross-School Showdowns**")
            st.markdown(
                "- **AI Rival Matchmaker:** Matches you with a runner who has similar race times—or generates a custom AI Rival even if you're the first runner on the site.\n"
                "- **Live Rival Taunts:** Your rival sends competitive taunts based on weekly mileage leads and race PRs."
            )


# ---------------------------------------------------------
# Track Splits, VDOT, AI Coach Plan, Altitude/Wind, Lane Staggers & Timer
# ---------------------------------------------------------
def render_splits_and_vdot_tools(default_5k_pr: str = "18:30", target_weekly_miles: float = 30.0):
    sub_splits, sub_vdot, sub_plan, sub_env, sub_track, sub_timer, sub_warmup = st.tabs([
        "⏱️ Positive / Negative Splits",
        "📈 VDOT & Workouts",
        "🗓️ AI Coach 7-Day Plan",
        "🏔️ Altitude, Heat & Wind",
        "🏟️ Lane Staggers",
        "🔊 Split Timer",
        "🏁 Meet Warm-Up",
    ])

    with sub_splits:
        c1, c2 = st.columns(2)
        with c1:
            distance_choice = st.selectbox(
                "Race Distance (Every Track & Road Event)",
                list(ALL_RACE_DISTANCES.keys()),
                index=3,
            )
        with c2:
            goal_time_str = st.text_input("Goal Finish Time (MM:SS or HH:MM:SS)", value="5:00")

        s1, s2 = st.columns([1.3, 1])
        with s1:
            split_strategy = st.radio(
                "Split Pacing Strategy",
                ["Even Splits", "Negative Split (Finish Faster)", "Positive Split (Bank Time Early)"],
                horizontal=True,
            )
        with s2:
            if split_strategy == "Even Splits":
                shift_pct = 0.0
                st.caption("Equal pace from gun to tape.")
            else:
                shift_pct = st.slider(
                    "Split Differential (% faster half)",
                    min_value=1.0,
                    max_value=10.0,
                    value=3.0,
                    step=0.5,
                )

        total_meters = ALL_RACE_DISTANCES[distance_choice]
        total_seconds = parse_time_to_seconds(goal_time_str)

        if not total_seconds or total_seconds <= 0:
            st.warning("Enter your goal time as MM:SS (for example, 4:45 or 17:30) or HH:MM:SS (e.g., 1:24:00).")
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
                "Recent Race Distance",
                ["1600m", "3200m", "5K (5000m)", "10K (10000m)"],
                index=2,
            )
        with vc2:
            ref_time_input = st.text_input(
                "Recent Race Time (MM:SS)",
                value=default_5k_pr if default_5k_pr else "18:30",
            )

        ref_meters_map = {
            "1600m": 1600.0,
            "3200m": 3200.0,
            "5K (5000m)": 5000.0,
            "10K (10000m)": 10000.0,
        }
        ref_sec = parse_time_to_seconds(ref_time_input)
        if not ref_sec or ref_sec < 180:
            st.warning("Enter a valid race time (e.g., 4:45 for 1600m or 18:30 for 5K).")
            vdot_score = 52.0
        else:
            vdot_score = compute_vdot(ref_meters_map[ref_dist_label], ref_sec)
            st.metric("🎯 Your Current VDOT Fitness Score", f"{vdot_score:.1f}")

            easy_slow = pace_per_mile_from_vo2_fraction(vdot_score, 0.62)
            easy_fast = pace_per_mile_from_vo2_fraction(vdot_score, 0.70)
            thresh_pace = pace_per_mile_from_vo2_fraction(vdot_score, 0.88)
            interval_pace = pace_per_mile_from_vo2_fraction(vdot_score, 0.98)
            rep_pace = pace_per_mile_from_vo2_fraction(vdot_score, 1.05)

            p_col, r_col = st.columns(2)
            with p_col:
                st.markdown("**🔥 Prescribed Training Paces (per Mile)**")
                paces_df = pd.DataFrame([
                    {"Zone": "Easy (E) — Daily & Long Runs", "Target Pace": f"{format_seconds_to_pace(easy_fast)} – {format_seconds_to_pace(easy_slow)} /mi"},
                    {"Zone": "Threshold (T) — Tempo Runs", "Target Pace": f"{format_seconds_to_pace(thresh_pace)} /mi"},
                    {"Zone": "Interval (I) — VO2max Repeats", "Target Pace": f"{format_seconds_to_pace(interval_pace)} /mi ({format_seconds_to_pace(interval_pace / 4.023, True)} /400m)"},
                    {"Zone": "Repetition (R) — Speed & Form", "Target Pace": f"{format_seconds_to_pace(rep_pace)} /mi ({format_seconds_to_pace(rep_pace / 8.046, True)} /200m)"},
                ])
                st.dataframe(paces_df, use_container_width=True, hide_index=True)

            with r_col:
                st.markdown("**🏅 Equivalent Race Predictions**")
                eq_rows = []
                for label, dist_m in [("800m", 800.0), ("1600m", 1600.0), ("3200m", 3200.0), ("5K", 5000.0), ("10K", 10000.0)]:
                    pred_s = predict_race_seconds_from_vdot(vdot_score, dist_m)
                    eq_rows.append({"Distance": label, "Predicted Time": format_seconds_to_pace(pred_s)})
                st.dataframe(pd.DataFrame(eq_rows), use_container_width=True, hide_index=True)

    with sub_plan:
        st.markdown("**🗓️ Personalized 7-Day Training Schedule (80/20 Polarized)**")
        pc1, pc2 = st.columns(2)
        with pc1:
            plan_miles = st.number_input("Target Weekly Mileage", min_value=10.0, max_value=120.0, value=float(target_weekly_miles), step=2.0)
        with pc2:
            plan_focus = st.selectbox("Training Phase", ["Base Building", "Mid-Season Speed & Threshold", "Championship Peak / Taper"])

        easy_p = format_seconds_to_pace(pace_per_mile_from_vo2_fraction(vdot_score, 0.66))
        tempo_p = format_seconds_to_pace(pace_per_mile_from_vo2_fraction(vdot_score, 0.88))
        int_400 = format_seconds_to_pace(pace_per_mile_from_vo2_fraction(vdot_score, 0.98) / 4.023, True)

        if "Base" in plan_focus:
            w_schedule = [
                ("Monday", f"{round(plan_miles * 0.16, 1)} mi Easy + 4 × 100m strides", f"{easy_p} /mi"),
                ("Tuesday", f"{round(plan_miles * 0.18, 1)} mi Fartlek (6 × 2 min surge / 1 min jog)", f"{tempo_p} surges"),
                ("Wednesday", f"{round(plan_miles * 0.14, 1)} mi Recovery Run + Core", f"{easy_p} /mi"),
                ("Thursday", f"{round(plan_miles * 0.18, 1)} mi Aerobic Hills + Drills", f"{easy_p} /mi"),
                ("Friday", f"{round(plan_miles * 0.10, 1)} mi Easy Shakeout", f"{easy_p} /mi"),
                ("Saturday", f"{round(plan_miles * 0.24, 1)} mi Progressive Long Run", f"{easy_p} → {tempo_p} /mi"),
                ("Sunday", "Rest / Mobility & Foam Roll", "Recovery"),
            ]
        elif "Mid-Season" in plan_focus:
            w_schedule = [
                ("Monday", f"{round(plan_miles * 0.15, 1)} mi Easy + Strides", f"{easy_p} /mi"),
                ("Tuesday", f"{round(plan_miles * 0.18, 1)} mi Track Intervals: 5 × 1000m (2:00 rest)", f"{int_400} /400m"),
                ("Wednesday", f"{round(plan_miles * 0.14, 1)} mi Easy Recovery", f"{easy_p} /mi"),
                ("Thursday", f"{round(plan_miles * 0.18, 1)} mi Cruise Threshold: 3 × 1 Mile (1:00 rest)", f"{tempo_p} /mi"),
                ("Friday", f"{round(plan_miles * 0.12, 1)} mi Pre-Meet Shakeout + 4 Strides", f"{easy_p} /mi"),
                ("Saturday", f"{round(plan_miles * 0.23, 1)} mi Race Day or Steady Long Run", "Race Effort"),
                ("Sunday", "Rest / Light Walk", "Recovery"),
            ]
        else:
            taper_mi = round(plan_miles * 0.65, 1)
            w_schedule = [
                ("Monday", f"{round(taper_mi * 0.20, 1)} mi Easy + 4 × 100m strides", f"{easy_p} /mi"),
                ("Tuesday", f"{round(taper_mi * 0.24, 1)} mi Sharpener: 4 × 400m @ Race Pace (2:00 rest)", f"{int_400} /400m"),
                ("Wednesday", f"{round(taper_mi * 0.18, 1)} mi Easy Recovery", f"{easy_p} /mi"),
                ("Thursday", f"{round(taper_mi * 0.20, 1)} mi Easy + 3 × 200m smooth", f"{easy_p} /mi"),
                ("Friday", f"{round(taper_mi * 0.18, 1)} mi Course Walk + 15 min Shakeout", f"{easy_p} /mi"),
                ("Saturday", "🏆 CHAMPIONSHIP RACE DAY", "All-Out Effort"),
                ("Sunday", "Rest & Celebrate", "Recovery"),
            ]
        st.dataframe(pd.DataFrame(w_schedule, columns=["Day", "Session", "Target Pace"]), use_container_width=True, hide_index=True)

    with sub_env:
        e1, e2, e3 = st.columns(3)
        with e1:
            st.markdown("**🏔️ Altitude Oxygen Converter**")
            alt_time_str = st.text_input("Sea-Level 5K / Race Time", value="17:30")
            elev_ft = st.number_input("Venue Elevation (feet)", min_value=0, max_value=12000, value=5400, step=200)
            alt_sec = parse_time_to_seconds(alt_time_str)
            if alt_sec:
                ret = altitude_vo2_retention(elev_ft)
                alt_equiv_sec = alt_sec / ret
                st.metric(
                    f"Equivalent Time at {elev_ft:,} ft",
                    format_seconds_to_pace(alt_equiv_sec, True),
                    delta=f"+{round(alt_equiv_sec - alt_sec, 1)}s slower due to thinner air",
                    delta_color="inverse",
                )
        with e2:
            st.markdown("**🌡️ Heat & Humidity Adjuster**")
            base_pace_str = st.text_input("Cool-Weather Pace (/mi)", value="6:00")
            temp_f = st.slider("Temp (°F)", min_value=50, max_value=105, value=82)
            humidity_pct = st.slider("Humidity (%)", min_value=10, max_value=100, value=55)
            bp_sec = parse_time_to_seconds(base_pace_str)
            if bp_sec:
                heat_pen = max(0.0, (temp_f - 60) * 0.45) + max(0.0, (humidity_pct - 50) * 0.12)
                st.metric(
                    "Hot-Weather Target Pace",
                    f"{format_seconds_to_pace(bp_sec + heat_pen)} /mi",
                    delta=f"+{heat_pen:.1f} sec/mi slowdown",
                    delta_color="inverse",
                )
        with e3:
            st.markdown("**💨 Wind Resistance & Fueling**")
            wind_mph = st.slider("Headwind (+) / Tailwind (-) mph", min_value=-20, max_value=25, value=12)
            wind_delta_sec = round(wind_mph * 0.85 if wind_mph > 0 else wind_mph * 0.45, 1)
            body_wt = st.number_input("Body Weight (lbs)", min_value=80, max_value=300, value=140, step=2)
            st.metric(
                "Wind Pace Impact",
                f"{wind_delta_sec:+.1f} sec/mi",
                delta="Headwind penalty" if wind_delta_sec > 0 else "Tailwind boost",
                delta_color="inverse" if wind_delta_sec > 0 else "normal",
            )
            st.caption(f"Pre-race fuel: `{round(body_wt * 0.8)}g` carbs + `{round(body_wt * 0.12)} oz` water 2.5 hrs prior.")

    with sub_track:
        st.markdown("**🏟️ Standard 400m Track Lane Stagger & Extra Distance Reference**")
        st.caption("Running in Lane 2 instead of the rail in Lane 1 adds +7.67m per lap (+30.7m over a 1600m race = ~4.5 seconds!).")
        lane_rows = []
        for lane in range(1, 9):
            extra_per_lap = round((lane - 1) * 7.67, 2)
            stagger_200 = round(extra_per_lap / 2.0, 2)
            stagger_400 = extra_per_lap
            extra_1600 = round(extra_per_lap * 4.0, 1)
            lane_rows.append({
                "Lane": f"Lane {lane}",
                "200m Stagger": f"+{stagger_200} m",
                "400m Stagger": f"+{stagger_400} m",
                "Extra Distance in 1600m (if wide)": f"+{extra_1600} m",
            })
        st.dataframe(pd.DataFrame(lane_rows), use_container_width=True, hide_index=True)

    with sub_timer:
        st.caption("Track-side split stopwatch with automatic audio beep every target lap.")
        target_lap_sec = st.number_input("Target Lap Beep Interval (seconds)", min_value=15.0, max_value=600.0, value=round(lap_400_sec, 1), step=0.5)
        timer_html = f"""
        <div style="background:#1c2541; color:#f8fafc; padding:18px; border-radius:12px; font-family:sans-serif;">
          <div style="font-size:42px; font-weight:bold; text-align:center; margin-bottom:12px;" id="clock">00:00.0</div>
          <div style="display:flex; gap:10px; justify-content:center; margin-bottom:14px;">
            <button onclick="startTimer()" style="background:#22c55e; color:#000; border:none; padding:10px 18px; border-radius:8px; font-weight:bold; cursor:pointer;">Start</button>
            <button onclick="recordLap()" style="background:#38bdf8; color:#000; border:none; padding:10px 18px; border-radius:8px; font-weight:bold; cursor:pointer;">Record Lap</button>
            <button onclick="resetTimer()" style="background:#ef4444; color:#fff; border:none; padding:10px 18px; border-radius:8px; font-weight:bold; cursor:pointer;">Reset</button>
          </div>
          <div id="laps" style="font-size:15px; max-height:160px; overflow-y:auto;"></div>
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
            div.innerHTML = '<div><b>Lap ' + lapCount + ':</b> ' + fmt(split) + ' (Total: ' + fmt(elapsed) + ')</div>' + div.innerHTML;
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
        st.markdown("**🏁 Interactive Meet-Day Warm-Up Routine**")
        race_ev = st.selectbox("Select Today's Event", ["800m / 1600m (Mid-Distance)", "3200m / 5K Cross Country"])
        if "800m" in race_ev:
            steps = [
                "T-60 min: Sip 8–12 oz water/electrolytes; pin hip number & check spike length",
                "T-45 min: 10–12 min easy shakeout jog + light calf/hip mobility",
                "T-25 min: Dynamic drills (A-skips, B-skips, high knees, butt kicks, leg swings)",
                "T-15 min: Put on racing spikes + 4 × 100m progressive strides @ mile pace",
                "T-5 min: Check in with clerk of course & stay loose",
            ]
        else:
            steps = [
                "T-65 min: Course walk (check sharp turns, hills & footing) + sip water",
                "T-45 min: 12–15 min progressive warm-up jog with team",
                "T-25 min: Dynamic drills (leg swings, carioca, lunges, skipping)",
                "T-15 min: Lace spikes/flats + 4 × 100m strides @ 5K race rhythm",
                "T-5 min: Final team huddle at starting box",
            ]
        for idx, s in enumerate(steps):
            st.checkbox(s, key=f"wu_{race_ev}_{idx}")


# ---------------------------------------------------------
# App Initialization & Session State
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

# High-Contrast Dark Theme CSS
st.markdown(
    """
    <style>
    .stApp, [data-testid="stAppViewContainer"], [data-testid="stHeader"], [data-testid="stSidebar"] {
        background-color: #0b132b !important;
        color: #f8fafc !important;
    }
    .stApp p, .stApp span, .stApp label, .stApp h1, .stApp h2, .stApp h3, .stApp h4,
    .stApp li, .stApp small, .stApp strong, .stApp em,
    .stApp div[data-testid="stCaptionContainer"],
    .stApp div[data-testid="stMetricValue"],
    .stApp div[data-testid="stMetricLabel"] {
        color: #f8fafc !important;
    }
    input, textarea, [data-baseweb="select"] > div, [data-baseweb="input"] > div {
        background-color: #1c2541 !important;
        color: #f8fafc !important;
        border-color: #334155 !important;
    }
    [data-baseweb="popover"], [data-baseweb="menu"], ul[role="listbox"], li[role="option"] {
        background-color: #1c2541 !important;
        color: #f8fafc !important;
    }
    li[role="option"]:hover {
        background-color: #2c3a67 !important;
    }
    button[kind="secondary"], button[kind="primary"], [data-testid="stFormSubmitButton"] button,
    [data-testid="stDownloadButton"] button, [data-testid="stPopover"] button {
        background-color: #1c2541 !important;
        color: #f8fafc !important;
        border: 1px solid #38bdf8 !important;
    }
    button[kind="primary"] {
        background-color: #0284c7 !important;
        color: #ffffff !important;
        font-weight: 700 !important;
    }
    [data-testid="stExpander"], [data-testid="stForm"] {
        background-color: #111c3a !important;
        border-color: #1e293b !important;
    }
    button[data-baseweb="tab"] p {
        color: #e2e8f0 !important;
    }
    button[data-baseweb="tab"][aria-selected="true"] p {
        color: #38bdf8 !important;
        font-weight: 700 !important;
    }
    code {
        background-color: #1c2541 !important;
        color: #38bdf8 !important;
    }
    .hero-card {
        background: linear-gradient(135deg, #111c3a 0%, #1c2541 100%);
        border: 2px solid #38bdf8;
        border-radius: 16px;
        padding: 28px;
        margin-bottom: 18px;
    }
    .signin-link-box {
        background-color: #0f172a;
        border: 1px solid #38bdf8;
        border-radius: 12px;
        padding: 16px 20px;
        margin-top: 12px;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

hdr_left, hdr_right = st.columns([4, 1.3])
with hdr_left:
    st.title("🏃 RUNNING RIVALS")
    st.caption("Find Your Running Rival • Free Mileage Tracker • Cross-Team Showdowns • AI Athletic.net Course Converter")
with hdr_right:
    st.write("")
    active_webhook = ""
    if st.session_state["user"]:
        u_curr = st.session_state["user"]
        active_webhook = f"https://runningrivels.com/webhook/watch?user={u_curr}&token={make_watch_token(u_curr)}"
    render_help_center(active_webhook)

# ---------------------------------------------------------
# Logged-Out Landing View ("Find Your Rival" Hero First!)
# ---------------------------------------------------------
if not st.session_state["user"]:
    st.markdown(
        """
        <div class="hero-card">
            <h2 style="margin-top:0; font-size: 32px;">⚔️ Find Your Rival</h2>
            <p style="font-size: 17px; color: #cbd5e1; margin-bottom: 0;">
                Match with a runner who has similar race times—or get paired with a custom AI Rival—so you can
                compete every week, compare mileage head-to-head, and receive live rival taunts.
            </p>
        </div>
        """,
        unsafe_allow_html=True,
    )

    cta_c1, cta_c2, cta_c3 = st.columns([2, 1.2, 1.8])
    with cta_c1:
        if st.button("⚔️ Find Your Rival", type="primary", use_container_width=True):
            st.session_state["show_find_rival_hero"] = True
            conn_g = get_db(sync_first=True)
            cur_g = conn_g.cursor()
            guest_match = ai_find_best_rival_match(cur_g, "", {}, 20.0, conn=conn_g)
            if guest_match:
                st.session_state["guest_matched_rival"] = guest_match
    with cta_c2:
        if st.button("🔐 Sign In / Join Free", use_container_width=True):
            st.session_state["show_auth_box"] = not st.session_state["show_auth_box"]

    # Interactive "Find Your Rival" Panel (Opens immediately on click!)
    if st.session_state["show_find_rival_hero"]:
        with st.container(border=True):
            st.markdown("### 🤖 AI Rival Matchmaker & About Running Rivals")
            st.markdown(
                "**How Running Rivals Works:** Enter any race PR below to match with a runner who has similar race times—"
                "even if nobody else from your school has joined yet, AI will create a rival matched to your speed and send you "
                "live taunts to keep you accountable. Track daily miles, sync `.GPX` watch runs, and convert any Athletic.net course."
            )

            g_col1, g_col2, g_col3 = st.columns([1.2, 1.2, 1.3])
            with g_col1:
                guest_ev = st.selectbox(
                    "Your Main Event",
                    ["1600m", "5K", "3200m", "400m", "100m"],
                    index=0,
                    key="guest_ev_sel",
                )
            with g_col2:
                default_guest_mark = {"1600m": "4:55", "5K": "17:45", "3200m": "10:40", "400m": "54.0", "100m": "11.80"}[guest_ev]
                guest_pr = st.text_input("Your Race Time (MM:SS)", value=default_guest_mark, key="guest_pr_in")
            with g_col3:
                st.write("")
                st.write("")
                if st.button("🎯 Match by My Race Time", type="primary", use_container_width=True):
                    conn_g = get_db(sync_first=True)
                    cur_g = conn_g.cursor()
                    guest_match = ai_find_best_rival_match(cur_g, "", {guest_ev: guest_pr}, 20.0, conn=conn_g)
                    if guest_match:
                        st.session_state["guest_matched_rival"] = guest_match
                        st.session_state["pending_pr"] = (guest_ev, guest_pr)

            matched = st.session_state.get("guest_matched_rival")
            if matched:
                st.session_state["pending_rival"] = matched["username"]
                pr_summary_bits = [f"**{k}:** `{v}`" for k, v in matched["prs"].items() if v]
                pr_line = "  •  ".join(pr_summary_bits) if pr_summary_bits else "Building their PR profile"
                sample_taunt = generate_ai_rival_taunt(
                    matched["username"],
                    "Runner",
                    18.0,
                    matched["week_miles"],
                    {guest_ev: guest_pr},
                    matched["prs"],
                )

                st.success(
                    f"### ⚔️ Your AI-Matched Rival: **{matched['username']}** ({matched['team']})\n"
                    f"{matched['reason']}\n\n"
                    f"**Rival Stats:** `{matched['week_miles']} mi` this week  |  `{matched['total_miles']} mi` total  |  {pr_line}\n\n"
                    f"💬 **Message from {matched['username']}:** _\"{sample_taunt}\"_"
                )

                st.markdown(
                    """
                    <div class="signin-link-box">
                        <span style="font-size:18px; font-weight:700;">🔥 Want to keep the rivalry going?</span>
                        <a href="#sign-in-section" style="color:#38bdf8; font-size:18px; font-weight:700; text-decoration:underline; margin-left:8px;">
                            Sign in here →
                        </a>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )
                if st.button(f"🚀 Sign In or Create Free Account to Lock In {matched['username']}", type="primary"):
                    st.session_state["show_auth_box"] = True

    st.markdown('<div id="sign-in-section"></div>', unsafe_allow_html=True)

    # Sign In / Create Free Account Section
    if st.session_state["show_auth_box"] or st.session_state["show_find_rival_hero"] or query_crew:
        st.divider()
        auth_header = (
            f"### 🔐 Sign In Here to Lock In **{st.session_state['pending_rival']}** as Your Rival"
            if st.session_state["pending_rival"]
            else "### 🔐 Sign In or Create Your Free Account"
        )
        st.markdown(auth_header)

        tab_login, tab_signup = st.tabs(["Sign In", "Create Free Account"])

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
                new_u = st.text_input("Choose a Username")
                new_p = st.text_input("Choose a Password", type="password")
                new_team = st.text_input(
                    "Team / School Crew (optional)",
                    value=query_crew,
                    placeholder="e.g., Ramona XC",
                )
                if st.form_submit_button("Create Free Account & Start Rivalry", type="primary"):
                    if not new_u.strip() or not new_p:
                        st.error("Username and password are required.")
                    else:
                        conn = get_db(sync_first=True)
                        cur = conn.cursor()
                        cur.execute("SELECT username FROM users WHERE username = ?", (new_u.strip(),))
                        if cur.fetchone():
                            st.error("That username is already taken.")
                        else:
                            locked_riv = (
                                st.session_state["pending_rival"]
                                if st.session_state["pending_rival"] != new_u.strip()
                                else ""
                            )
                            p_ev, p_val = st.session_state["pending_pr"]
                            init_100 = p_val if p_ev == "100m" else ""
                            init_400 = p_val if p_ev == "400m" else ""
                            init_1600 = p_val if p_ev == "1600m" else ""
                            init_3200 = p_val if p_ev == "3200m" else ""
                            init_5k = p_val if p_ev == "5K" else ""

                            cur.execute(
                                "INSERT INTO users (username, password_hash, team, rival, pr_100, pr_400, pr_1600, pr_3200, pr_5k) "
                                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                                (
                                    new_u.strip(),
                                    hash_password(new_p),
                                    new_team.strip(),
                                    locked_riv,
                                    init_100,
                                    init_400,
                                    init_1600,
                                    init_3200,
                                    init_5k,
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
            st.subheader(f"🔥 {query_crew} Crew Mileage Leaders")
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
            st.subheader("🔥 Live Community Running Mileage Leaders")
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
            df_lead = pd.DataFrame(leaders, columns=["Runner", "Crew", "Total Miles", "Runs"])
            df_lead["Total Miles"] = df_lead["Total Miles"].round(1)
            st.dataframe(df_lead, use_container_width=True, hide_index=True)
        else:
            st.info("Create a free account to claim #1 on the running mileage leaderboard.")

        st.markdown(
            "### Why Runners & Cross Country Teams Use Running Rivals\n"
            "**Running Rivals** (`runningrivels.com`) is a free running log, track & cross country calculator, "
            "and head-to-head rivalry app built for high school, college, and club runners:\n"
            "- **AI Rival Matchmaker & Virtual Rivals:** Matches you with a runner who has similar race times—or generates an AI Rival with live taunts even if you're the first on the site.\n"
            "- **Cross-Team Running Rivalries:** Challenge any runner from your school or a rival team in weekly mileage battles.\n"
            "- **AI Athletic.net Course Converter:** Convert times automatically between Woodbridge, Mt. SAC, Woodward Park, Crystal Springs, and any race on Athletic.net.\n"
            "- **100m Sprinter vs. 1600m / 5K Equalizer:** Compare sprint times against distance PRs on a 1,000-point scale."
        )

    with right_col:
        render_splits_and_vdot_tools()

    with st.expander("About Running Rivals, Privacy Policy & Terms"):
        st.write(
            "Running Rivals stores your username, logged running mileage, and optional race PRs "
            "to power team leaderboards, cross-school rivalries, and running streak tracking."
        )
    st.stop()


# ---------------------------------------------------------
# Logged-In Dashboard
# ---------------------------------------------------------
username = st.session_state["user"]
conn = get_db(sync_first=True)
cur = conn.cursor()

cur.execute(
    "SELECT team, pr_1600, pr_3200, pr_5k, rival, weekly_goal, goal_race_name, goal_race_date, pr_100, pr_400 "
    "FROM users WHERE username = ?",
    (username,),
)
user_profile = cur.fetchone() or ("", "", "", "", "", 25.0, "", "", "", "")
user_team, pr_1600, pr_3200, pr_5k, user_rival, weekly_goal, goal_race_name, goal_race_date, pr_100, pr_400 = user_profile
weekly_goal = float(weekly_goal) if weekly_goal else 25.0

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
    sum(
        float(r[2])
        for r in my_runs
        if parse_run_date_safe(r[1]) >= week_start
    ),
    1,
)
last_7d_miles, chronic_wk_avg, acwr_ratio = compute_acwr(my_runs, today_dt)

# Live Rival Stats (syncs AI rival mileage & sends automatic daily taunts)
rival_week_miles = 0.0
rival_total_miles = 0.0
rival_streak = 0
rival_team_display = ""
riv_runs_all = []
rival_prs_dict = {}

if user_rival:
    sync_ai_rival_weekly_runs(cur, user_rival, week_miles)
    conn.commit()
    safe_sync(conn)

    cur.execute("SELECT team, pr_100, pr_400, pr_1600, pr_3200, pr_5k FROM users WHERE username = ?", (user_rival,))
    rt_row = cur.fetchone()
    if rt_row:
        rival_team_display = rt_row[0] if rt_row[0] else "Independent"
        rival_prs_dict = {
            "100m": rt_row[1] or "",
            "400m": rt_row[2] or "",
            "1600m": rt_row[3] or "",
            "3200m": rt_row[4] or "",
            "5K": rt_row[5] or "",
        }
    else:
        rival_team_display = "Independent"

    cur.execute("SELECT run_date, miles FROM runs WHERE username = ?", (user_rival,))
    riv_runs_all = cur.fetchall()
    rival_total_miles = round(sum(float(x[1]) for x in riv_runs_all), 1)
    rival_streak = calculate_streak([x[0] for x in riv_runs_all])
    rival_week_miles = round(
        sum(
            float(x[1])
            for x in riv_runs_all
            if parse_run_date_safe(x[0]) >= week_start
        ),
        1,
    )

    my_prs_dict = {"100m": pr_100, "400m": pr_400, "1600m": pr_1600, "3200m": pr_3200, "5K": pr_5k}
    maybe_deliver_automatic_rival_taunt(
        conn, cur, username, user_rival, week_miles, rival_week_miles, my_prs_dict, rival_prs_dict
    )

has_weekly_crown = False
crew_weekly_leader = ""
if user_team:
    cur.execute("SELECT username FROM users WHERE team = ?", (user_team,))
    crew_members = [x[0] for x in cur.fetchall()]
    best_wk = -1.0
    for cm in crew_members:
        cur.execute("SELECT run_date, miles FROM runs WHERE username = ?", (cm,))
        cm_wk = sum(
            float(x[1])
            for x in cur.fetchall()
            if parse_run_date_safe(x[0]) >= week_start
        )
        if cm_wk > best_wk and cm_wk > 0:
            best_wk = cm_wk
            crew_weekly_leader = cm
    if crew_weekly_leader == username:
        has_weekly_crown = True

top_l, top_r = st.columns([4, 1])
with top_l:
    crown_badge = " 👑 Weekly Crew Crown Holder" if has_weekly_crown else ""
    st.markdown(f"### Welcome back, **{username}** {f'({user_team})' if user_team else ''}{crown_badge}")
    if earned_badges:
        st.caption("Badges Earned: " + "  •  ".join(earned_badges))
with top_r:
    if st.button("Sign Out"):
        st.session_state["user"] = None
        st.rerun()

# Live Top-of-Dashboard Rival Tug-of-War, Overtake Alert & Latest Taunt
if user_rival:
    diff_wk = round(week_miles - rival_week_miles, 1)
    combined_wk = max(week_miles + rival_week_miles, 0.1)
    my_share = min(max(week_miles / combined_wk, 0.05), 0.95) if (week_miles > 0 or rival_week_miles > 0) else 0.5
    cross_tag = f" ({rival_team_display})" if rival_team_display else ""
    w_cnt, l_cnt, t_cnt = compute_rivalry_series_record(my_runs, riv_runs_all, today_dt)

    if diff_wk < 0:
        st.error(
            f"🚨 **RIVAL OVERTAKE ALERT:** **{user_rival}**{cross_tag} leads this week's mileage showdown "
            f"**{rival_week_miles} mi** to **{week_miles} mi** (`+{abs(diff_wk)} mi` ahead | 8-Wk Series: `{w_cnt}W-{l_cnt}L-{t_cnt}T`)!"
        )
    elif diff_wk > 0:
        st.success(
            f"⚔️ **WEEKLY RIVAL SHOWDOWN:** You lead **{user_rival}**{cross_tag} **{week_miles} mi** to **{rival_week_miles} mi** "
            f"(`+{diff_wk} mi` ahead | 8-Wk Series: `{w_cnt}W-{l_cnt}L-{t_cnt}T`)!"
        )
    else:
        st.info(f"⚔️ **WEEKLY RIVAL SHOWDOWN:** Dead heat with **{user_rival}**{cross_tag} at **{week_miles} mi** each (8-Wk Series: `{w_cnt}W-{l_cnt}L-{t_cnt}T`)!")

    st.progress(my_share, text=f"Weekly Rivalry Tug-of-War: {username} ({week_miles} mi) vs. {user_rival} ({rival_week_miles} mi)")

    cur.execute(
        "SELECT message FROM nudges WHERE sender = ? AND receiver = ? ORDER BY id DESC LIMIT 1",
        (user_rival, username),
    )
    latest_taunt_row = cur.fetchone()
    if latest_taunt_row:
        st.warning(f"💬 **Latest from {user_rival}:** _{latest_taunt_row[0]}_")

if acwr_ratio > 1.5 and last_7d_miles >= 15.0:
    st.warning(
        f"🛡️ **ACWR Injury Shield Alert:** Your 7-day volume (`{last_7d_miles} mi`) is `{acwr_ratio}x` your 4-week average "
        f"(`{chronic_wk_avg} mi/wk`). Keep workload spikes under `1.3x` to prevent stress fractures and shin splints."
    )
elif len(my_runs) >= 3:
    last_three_rpe = [int(r[10] or 5) for r in my_runs[:3]]
    if all(x >= 8 for x in last_three_rpe):
        st.warning(
            "⚠️ **Recovery Guard Alert:** Your last 3 logged runs were all high-effort (`8+ RPE`). "
            "Consider an Easy recovery run or cross-training day."
        )

if goal_race_name and goal_race_date:
    try:
        r_dt = parse_run_date_safe(goal_race_date)
        days_left = (r_dt - today_dt).days
        if days_left >= 0:
            taper_mult = 0.6 if days_left <= 7 else (0.8 if days_left <= 14 else 1.0)
            target_taper_mi = round(weekly_goal * taper_mult, 1)
            st.info(
                f"🏁 **{goal_race_name}** in **{days_left} days** ({r_dt}) — "
                f"Recommended Taper Target This Week: **{target_taper_mi} mi** ({int(taper_mult * 100)}% volume)"
            )
    except Exception:
        pass

k1, k2, k3, k4 = st.columns(4)
k1.metric("🔥 Current Streak", f"{streak_days} days")
k2.metric("📅 This Week (Mon–Sun)", f"{week_miles} / {weekly_goal:.0f} mi", delta=f"{last_7d_miles} mi in last 7 days")
k3.metric("🛣️ Lifetime Miles", f"{total_miles} mi", delta=f"ACWR Load: {acwr_ratio}x")
k4.metric("⚔️ Locked Rival", f"{user_rival} ({rival_team_display})" if user_rival else "None set")

prog_pct = min(week_miles / max(weekly_goal, 1.0), 1.0)
st.progress(prog_pct, text=f"Weekly Mileage Goal Progress: {int(prog_pct * 100)}%")

# ---------------------------------------------------------
# Main Navigation Tabs (Rivalries FIRST, AI Course & Event Converter SECOND)
# ---------------------------------------------------------
tab_rival, tab_converter, tab_log, tab_feed, tab_board, tab_gear, tab_calc = st.tabs([
    "⚔️ Rivalries",
    "⚖️ Course & Event Converter",
    "⌚ Log / Import Run",
    "👊 Crew Activity & Kudos",
    "🏆 Leaderboard, Relays & XC Meet",
    "👟 Shoes, PRs & Recruiting",
    "📈 Splits, VDOT, AI Plan & Timer",
])

# ---------------------------------------------------------
# Page 1: Rivalries (First Page — AI Rival Matchmaker + AI Taunts)
# ---------------------------------------------------------
with tab_rival:
    st.subheader("⚔️ Cross-Team & AI Rival Arena")
    st.caption("Pick any runner on the site—or let AI match you with a real runner or create an AI Rival matched to your exact race times.")

    ai_bar_l, ai_bar_r1, ai_bar_r2 = st.columns([2.2, 1.1, 1.1])
    with ai_bar_l:
        st.markdown("**🤖 AI Rival Matchmaker & Taunt Engine:** Finds your closest race-time rival (even if you're the first runner on the site).")
    with ai_bar_r1:
        if st.button("🤖 AI Match My Rival", type="primary", use_container_width=True):
            ai_pick = ai_find_best_rival_match(
                cur,
                username,
                {"100m": pr_100, "400m": pr_400, "1600m": pr_1600, "3200m": pr_3200, "5K": pr_5k},
                week_miles,
                conn=conn,
            )
            if ai_pick:
                st.session_state["ai_suggested_rival"] = ai_pick
                st.session_state["rival_filter_input"] = ""
                st.session_state["rival_selectbox"] = f"{ai_pick['username']} ({ai_pick['team']})"
                st.rerun()
    with ai_bar_r2:
        if st.button("🎲 Get Rival Taunt", use_container_width=True):
            target_taunter = user_rival or (
                st.session_state["ai_suggested_rival"]["username"]
                if "ai_suggested_rival" in st.session_state else ""
            )
            if target_taunter:
                cur.execute(
                    "SELECT pr_100, pr_400, pr_1600, pr_3200, pr_5k FROM users WHERE username = ?",
                    (target_taunter,),
                )
                tp_row = cur.fetchone() or ("", "", "", "", "")
                t_prs = {"100m": tp_row[0], "400m": tp_row[1], "1600m": tp_row[2], "3200m": tp_row[3], "5K": tp_row[4]}
                cur.execute("SELECT run_date, miles FROM runs WHERE username = ?", (target_taunter,))
                t_wk = round(sum(float(x[1]) for x in cur.fetchall() if parse_run_date_safe(x[0]) >= week_start), 1)
                new_taunt = generate_ai_rival_taunt(
                    target_taunter,
                    username,
                    week_miles,
                    t_wk,
                    {"100m": pr_100, "400m": pr_400, "1600m": pr_1600, "3200m": pr_3200, "5K": pr_5k},
                    t_prs,
                )
                cur.execute(
                    "INSERT INTO nudges (sender, receiver, message, created_at) VALUES (?, ?, ?, ?)",
                    (target_taunter, username, f"🔥 RIVAL TAUNT: {new_taunt}", get_local_now().strftime("%Y-%m-%d %H:%M")),
                )
                conn.commit()
                safe_sync(conn)
                st.rerun()
            else:
                st.toast("Click 'AI Match My Rival' first so your rival can taunt you!")

    cur.execute("SELECT username, team FROM users WHERE username != ? ORDER BY username ASC", (username,))
    all_other_rows = cur.fetchall()

    if not all_other_rows:
        ensure_virtual_ai_rival_in_db(
            conn,
            cur,
            username,
            {"100m": pr_100, "400m": pr_400, "1600m": pr_1600, "3200m": pr_3200, "5K": pr_5k},
            week_miles,
        )
        cur.execute("SELECT username, team FROM users WHERE username != ? ORDER BY username ASC", (username,))
        all_other_rows = cur.fetchall()

    if "ai_suggested_rival" in st.session_state:
        sug = st.session_state["ai_suggested_rival"]
        st.info(
            f"🤖 **AI Suggested Rival:** **{sug['username']}** ({sug['team']}) — {sug['reason']} "
            f"Click **🔒 Lock In Rival** below to start competing!"
        )

    search_col, pick_col, lock_col = st.columns([1.3, 2.2, 1])
    with search_col:
        rival_filter_txt = st.text_input(
            "Filter by Name or School",
            placeholder="e.g., AI or Ramona",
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
            "Select Any Runner or AI Rival",
            option_labels,
            index=default_idx,
            key="rival_selectbox",
        )
        chosen_rival = option_usernames[option_labels.index(chosen_label)]

    with lock_col:
        st.write("")
        st.write("")
        if st.button("🔒 Lock In Rival", use_container_width=True):
            cur.execute("UPDATE users SET rival = ? WHERE username = ?", (chosen_rival, username))
            conn.commit()
            safe_sync(conn)
            if "ai_suggested_rival" in st.session_state:
                del st.session_state["ai_suggested_rival"]
            st.success(f"Locked in {chosen_rival} as your rival!")
            st.rerun()

    cur.execute(
        "SELECT team, pr_1600, pr_3200, pr_5k, pr_100, pr_400 FROM users WHERE username = ?",
        (chosen_rival,),
    )
    riv_prof = cur.fetchone() or ("", "", "", "", "", "")
    riv_team, riv_1600, riv_3200, riv_5k, riv_100, riv_400 = riv_prof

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
        st.info(
            f"### {username} ({user_team or 'You'})\n"
            f"- **This Week:** {week_miles} mi\n"
            f"- **Lifetime Miles:** {total_miles} mi\n"
            f"- **Active Streak:** {streak_days} days"
        )
    with c_them:
        st.warning(
            f"### {chosen_rival} ({riv_team or 'Independent'})\n"
            f"- **This Week:** {r_wk_miles} mi\n"
            f"- **Lifetime Miles:** {r_miles} mi\n"
            f"- **Active Streak:** {r_streak} days"
        )

    st.markdown("**📊 Tale of the Tape — Head-to-Head PR Comparison**")
    tape_rows = []
    pr_pairs = [
        ("100m Dash", pr_100, riv_100),
        ("400m Dash", pr_400, riv_400),
        ("1600m (1 Mile)", pr_1600, riv_1600),
        ("3200m (2 Mile)", pr_3200, riv_3200),
        ("5K Cross Country", pr_5k, riv_5k),
    ]
    for ev_lbl, my_mark, riv_mark in pr_pairs:
        s_me = parse_time_to_seconds(my_mark)
        s_riv = parse_time_to_seconds(riv_mark)
        if s_me and s_riv:
            adv = f"👑 {username}" if s_me < s_riv else (f"👑 {chosen_rival}" if s_riv < s_me else "Tie")
        elif s_me:
            adv = f"👑 {username}"
        elif s_riv:
            adv = f"👑 {chosen_rival}"
        else:
            adv = "-"
        tape_rows.append({
            "Event": ev_lbl,
            username: my_mark or "—",
            chosen_rival: riv_mark or "—",
            "Advantage": adv,
        })
    st.dataframe(pd.DataFrame(tape_rows), use_container_width=True, hide_index=True)

    st.markdown("**🔥 Throw Down the Gauntlet (One-Tap Challenges & AI Reply)**")
    g1, g2, g3 = st.columns(3)
    challenge_to_send = None
    with g1:
        if st.button("🔥 Streak Survival", use_container_width=True):
            challenge_to_send = f"GAUNTLET: First one to miss a daily run this week loses! ({username} vs {chosen_rival})"
    with g2:
        if st.button("⚡ Weekend Mileage Battle", use_container_width=True):
            challenge_to_send = f"GAUNTLET: Beat my weekly mileage ({week_miles} mi) before Sunday night!"
    with g3:
        if st.button("⚖️ Course / Event Showdown", use_container_width=True):
            challenge_to_send = f"GAUNTLET: Check the Course & Event Converter—let's compare our marks!"

    if challenge_to_send:
        cur.execute(
            "INSERT INTO nudges (sender, receiver, message, created_at) VALUES (?, ?, ?, ?)",
            (username, chosen_rival, challenge_to_send, get_local_now().strftime("%Y-%m-%d %H:%M")),
        )
        if "[AI]" in chosen_rival:
            reply_taunt = generate_ai_rival_taunt(
                chosen_rival,
                username,
                week_miles,
                r_wk_miles,
                {"100m": pr_100, "400m": pr_400, "1600m": pr_1600, "3200m": pr_3200, "5K": pr_5k},
                {"100m": riv_100, "400m": riv_400, "1600m": riv_1600, "3200m": riv_3200, "5K": riv_5k},
            )
            cur.execute(
                "INSERT INTO nudges (sender, receiver, message, created_at) VALUES (?, ?, ?, ?)",
                (chosen_rival, username, f"🔥 RIVAL TAUNT: {reply_taunt}", get_local_now().strftime("%Y-%m-%d %H:%M")),
            )
        conn.commit()
        safe_sync(conn)
        st.success(f"Challenge sent to {chosen_rival}!")
        st.rerun()

    with st.form("nudge_form"):
        nudge_msg = st.text_input("Custom Rival Trash-Talk / Nudge", value=f"Just logged my miles—your move, {chosen_rival}!")
        if st.form_submit_button("Send Nudge"):
            cur.execute(
                "INSERT INTO nudges (sender, receiver, message, created_at) VALUES (?, ?, ?, ?)",
                (username, chosen_rival, nudge_msg.strip(), get_local_now().strftime("%Y-%m-%d %H:%M")),
            )
            if "[AI]" in chosen_rival:
                reply_taunt = generate_ai_rival_taunt(
                    chosen_rival,
                    username,
                    week_miles,
                    r_wk_miles,
                    {"100m": pr_100, "400m": pr_400, "1600m": pr_1600, "3200m": pr_3200, "5K": pr_5k},
                    {"100m": riv_100, "400m": riv_400, "1600m": riv_1600, "3200m": riv_3200, "5K": riv_5k},
                )
                cur.execute(
                    "INSERT INTO nudges (sender, receiver, message, created_at) VALUES (?, ?, ?, ?)",
                    (chosen_rival, username, f"🔥 RIVAL TAUNT: {reply_taunt}", get_local_now().strftime("%Y-%m-%d %H:%M")),
                )
            conn.commit()
            safe_sync(conn)
            st.success(f"Nudge sent to {chosen_rival}!")
            st.rerun()

    story_bytes = generate_story_card_png(
        "RUNNING RIVALS",
        f"{username} vs. {chosen_rival}",
        [
            (f"{username} ({user_team or 'Independent'})", f"{week_miles} mi wk  |  {total_miles} mi total ({streak_days}d streak)"),
            (f"{chosen_rival} ({riv_team or 'Independent'})", f"{r_wk_miles} mi wk  |  {r_miles} mi total ({r_streak}d streak)"),
            ("Rivalry Status", f"{username} leads by {round(week_miles - r_wk_miles, 1)} mi" if week_miles >= r_wk_miles else f"{chosen_rival} leads by {round(r_wk_miles - week_miles, 1)} mi"),
        ],
    )
    if story_bytes:
        st.download_button(
            label="📸 Download Rivalry Showdown Story Card (PNG)",
            data=story_bytes,
            file_name=f"running_rivals_{username}_vs_{chosen_rival}.png",
            mime="image/png",
        )

    cur.execute(
        "SELECT sender, message, created_at FROM nudges WHERE receiver = ? ORDER BY id DESC LIMIT 10",
        (username,),
    )
    incoming_nudges = cur.fetchall()
    if incoming_nudges:
        st.divider()
        st.subheader("📩 Incoming Rival Taunts & Challenges")
        for sender, msg, ts in incoming_nudges:
            st.write(f"**{sender}** ({ts}): _{msg}_")

    st.divider()
    st.subheader("🏛️ Live Rivalry Hall of Fame")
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
            "Margin": f"{round(abs(w1 - w2), 1)} mi",
        })
    if hof_rows:
        st.dataframe(pd.DataFrame(hof_rows), use_container_width=True, hide_index=True)
    else:
        st.info("Lock in a rival above to appear on the Rivalry Hall of Fame!")


# ---------------------------------------------------------
# Page 2: AI-Powered Athletic.net Course Converter & Event Equalizer
# ---------------------------------------------------------
with tab_converter:
    st.subheader("🤖 AI Athletic.net Course Converter & Event Equalizer")
    st.caption(
        "Type ANY two races or courses ever run on Athletic.net—AI automatically pulls Athletic.net course records, "
        "terrain adjustments, and cross-race data with zero copy-pasting."
    )

    conv_course_anet, conv_event_tab = st.tabs([
        "📊 AI Athletic.net Course-to-Course Converter",
        "⚡ 100m Sprinter vs. 1600m / 5K Equalizer",
    ])

    with conv_course_anet:
        preset_names = list(BUILTIN_COURSES.keys())

        p_col1, p_col2 = st.columns(2)
        with p_col1:
            quick_a = st.selectbox(
                "Quick-Pick Famous Course A (or type any race below)",
                ["Custom / Type Any Athletic.net Race Below"] + preset_names,
                index=1,
            )
            race_a_input = st.text_input(
                "Race / Course A (Type ANY Athletic.net Meet or Course)",
                value="Woodbridge Cross Country Classic (SilverLakes 3.0 mi)" if quick_a.startswith("Custom") else quick_a,
                placeholder="e.g., Woodbridge XC, Guajome Park, Clovis Invite, NXR Glendoveer...",
            )

        with p_col2:
            quick_b = st.selectbox(
                "Quick-Pick Famous Course B (or type any race below)",
                ["Custom / Type Any Athletic.net Race Below"] + preset_names,
                index=2,
            )
            race_b_input = st.text_input(
                "Race / Course B (Type ANY Athletic.net Meet or Course)",
                value="Mt. SAC Cross Country Course (2.93 / 3.0 mi)" if quick_b.startswith("Custom") else quick_b,
                placeholder="e.g., Mt. SAC, Woodward Park State Meet, Crystal Springs...",
            )

        t_col1, t_col2 = st.columns(2)
        with t_col1:
            your_time_a_str = st.text_input("Your Time at Race A (MM:SS)", value="15:30")
        with t_col2:
            rival_time_b_str = st.text_input("Optional: Rival's Time at Race B (MM:SS)", value="16:35")

        if st.button("🤖 Convert Automatically with AI", type="primary", use_container_width=True):
            in_sec_a = parse_time_to_seconds(your_time_a_str)
            if not in_sec_a:
                st.error("Enter a valid finish time like `15:30` or `18:12.4`.")
            elif not race_a_input.strip() or not race_b_input.strip():
                st.error("Enter both Race A and Race B names.")
            else:
                with st.spinner(f"AI analyzing Athletic.net course data for {race_a_input} → {race_b_input}..."):
                    ai_res = ai_convert_athletic_net_courses(
                        race_a_input.strip(),
                        race_b_input.strip(),
                        your_time_a_str.strip(),
                        in_sec_a,
                    )
                st.session_state["last_ai_conv"] = (ai_res, your_time_a_str.strip(), rival_time_b_str.strip())

        if "last_ai_conv" in st.session_state:
            ai_res, saved_time_a, saved_rival_b = st.session_state["last_ai_conv"]
            conv_sec = ai_res["converted_sec"]
            in_sec = parse_time_to_seconds(saved_time_a) or conv_sec
            diff_sec = round(conv_sec - in_sec, 1)

            st.success(
                f"### Equivalent Time at {ai_res['race_b_resolved']}: **`{format_seconds_to_pace(conv_sec, True)}`** "
                f"(`{diff_sec:+.1f}s` {'slower' if diff_sec > 0 else 'faster'} than `{saved_time_a}`)"
            )

            m1, m2, m3 = st.columns(3)
            m1.metric("Race A Distance", ai_res["dist_a"])
            m2.metric("Race B Distance", ai_res["dist_b"])
            m3.metric("Course Multiplier", f"{ai_res['multiplier']:.4f}x")

            st.info(f"**AI Athletic.net Calibration ({ai_res['source']}):** {ai_res['explanation']}")

            riv_sec_b = parse_time_to_seconds(saved_rival_b)
            if riv_sec_b:
                diff_b = round(riv_sec_b - conv_sec, 1)
                if diff_b > 0:
                    st.success(
                        f"🏆 Your `{saved_time_a}` at **{ai_res['race_a_resolved']}** converts to **`{format_seconds_to_pace(conv_sec, True)}`**—"
                        f"beating your rival's `{saved_rival_b}` at **{ai_res['race_b_resolved']}** by **{diff_b} seconds**!"
                    )
                elif diff_b < 0:
                    st.warning(
                        f"⚔️ Your `{saved_time_a}` at **{ai_res['race_a_resolved']}** converts to **`{format_seconds_to_pace(conv_sec, True)}`**—"
                        f"trailing your rival's `{saved_rival_b}` at **{ai_res['race_b_resolved']}** by **{abs(diff_b)} seconds**."
                    )
                else:
                    st.info("Exact course-adjusted tie!")

            if ai_res["sample_comparisons"]:
                st.markdown("**📊 AI-Retrieved Athletic.net Benchmarks Across Both Courses**")
                st.dataframe(pd.DataFrame(ai_res["sample_comparisons"]), use_container_width=True, hide_index=True)

    with conv_event_tab:
        ec1, ec2 = st.columns(2)
        event_names = list(EVENT_BENCHMARKS.keys())

        with ec1:
            st.markdown(f"**Runner A ({username})**")
            ev_a = st.selectbox("Runner A Event", event_names, index=4, key="ev_a")
            default_a = pr_1600 if pr_1600 else "4:45"
            time_a_str = st.text_input("Runner A Time (e.g. 11.40 or 4:45)", value=default_a, key="t_a")

        with ec2:
            rival_label_box = user_rival if user_rival else "Rival"
            st.markdown(f"**Runner B ({rival_label_box})**")
            ev_b = st.selectbox("Runner B Event", event_names, index=0, key="ev_b")
            time_b_str = st.text_input("Runner B Time (e.g. 11.35 or 17:30)", value="11.45", key="t_b")

        sec_a = parse_time_to_seconds(time_a_str)
        sec_b = parse_time_to_seconds(time_b_str)

        if sec_a and sec_b:
            pts_a = compute_cross_event_points(ev_a, sec_a)
            pts_b = compute_cross_event_points(ev_b, sec_b)

            equiv_a_in_b = convert_points_to_event_seconds(pts_a, ev_b)
            equiv_b_in_a = convert_points_to_event_seconds(pts_b, ev_a)

            m_a, m_b = st.columns(2)
            m_a.metric(
                f"{username} Performance Score ({ev_a})",
                f"{pts_a} pts",
                delta=f"Equals {format_seconds_to_pace(equiv_a_in_b, True)} in {ev_b}",
            )
            m_b.metric(
                f"{rival_label_box} Performance Score ({ev_b})",
                f"{pts_b} pts",
                delta=f"Equals {format_seconds_to_pace(equiv_b_in_a, True)} in {ev_a}",
            )

            if pts_a > pts_b:
                st.success(
                    f"🏆 **{username}** wins the cross-event matchup by **{round(pts_a - pts_b, 1)} points**! "
                    f"({username}'s `{time_a_str}` {ev_a} equals **`{format_seconds_to_pace(equiv_a_in_b, True)}`** in the {ev_b})."
                )
            elif pts_b > pts_a:
                st.warning(
                    f"🏆 **{rival_label_box}** wins the cross-event matchup by **{round(pts_b - pts_a, 1)} points**! "
                    f"({rival_label_box}'s `{time_b_str}` {ev_b} equals **`{format_seconds_to_pace(equiv_b_in_a, True)}`** in the {ev_a})."
                )
            else:
                st.info("Exact cross-event tie!")

            with st.expander(f"See {username}'s Exact Equivalent Marks Across All Events ({pts_a} pts)"):
                conv_rows = []
                for e_name in event_names:
                    eq_s = convert_points_to_event_seconds(pts_a, e_name)
                    conv_rows.append({
                        "Event": e_name,
                        "Equivalent Mark": format_seconds_to_pace(eq_s, True),
                    })
                st.dataframe(pd.DataFrame(conv_rows), use_container_width=True, hide_index=True)
        else:
            st.info("Enter valid times for both runners (for example `11.40` for 100m or `4:45` for 1600m).")


# ---------------------------------------------------------
# Page 3: Log Run + Elevation GAP GPX Importer & CSV Export
# ---------------------------------------------------------
with tab_log:
    col_import, col_form = st.columns([1.05, 1])

    default_miles = 3.0
    default_minutes = 24.0
    default_date = get_local_today()
    default_notes = ""
    default_elev = 0.0
    gpx_coords = (None, None, None, None)

    with col_import:
        st.subheader("⌚ Import Watch Workout (.GPX)")
        gpx_file = st.file_uploader(
            "Upload a .GPX export from Garmin Connect, Apple Watch, or Strava",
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
                default_notes = f"Watch GPX: {parsed['title']}"
                gpx_coords = (parsed["start_lat"], parsed["start_lon"], parsed["end_lat"], parsed["end_lon"])

                st.success(f"Loaded {parsed['miles']} mi in {parsed['minutes']} min ({parsed['date']})")

                if parsed["elev_gain_ft"] > 0 and parsed["gap_pace"]:
                    st.info(
                        f"⛰️ **Elevation Gain:** +{int(parsed['elev_gain_ft'])} ft  |  "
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
                    st.info(f"🔁 **{course_msg}**")

                if not parsed["splits_df"].empty:
                    st.markdown("**⏱️ Mile-by-Mile Splits (Free)**")
                    st.dataframe(parsed["splits_df"], use_container_width=True, hide_index=True)

                if not parsed["map_df"].empty:
                    st.caption("Route preview (first & last 200m trimmed for home privacy):")
                    st.map(parsed["map_df"], zoom=13)
            else:
                st.error("Could not find valid GPS trackpoints in that .GPX file.")

        with st.expander("📲 Automatic Apple Watch / Shortcut Sync URL"):
            watch_token = make_watch_token(username)
            webhook_url = f"https://runningrivels.com/webhook/watch?user={username}&token={watch_token}"
            st.caption("Paste this personal URL into Health Auto Export (iOS) or your Apple Shortcut:")
            st.code(webhook_url, language="text")

    with col_form:
        st.subheader("📝 Save Run to Streak")
        shoe_options = ["None"] + [s[1] for s in my_shoes]
        with st.form("log_run_form"):
            run_date = st.date_input("Run Date", value=default_date)
            miles = st.number_input("Distance (miles)", min_value=0.1, max_value=100.0, value=float(default_miles), step=0.01)
            minutes = st.number_input("Duration (minutes)", min_value=1.0, max_value=1000.0, value=float(default_minutes), step=0.1)
            surf_col, shoe_col = st.columns(2)
            with surf_col:
                surface_val = st.selectbox("Surface", ["Road", "Dirt / Trail", "Track", "Grass / XC", "Treadmill"])
            with shoe_col:
                selected_shoe = st.selectbox("Running Shoe", shoe_options)
            rpe_val = st.slider("Effort Level (RPE 1 = Easy Jog, 10 = All-Out Race)", min_value=1, max_value=10, value=5)
            soreness_val = st.selectbox("How Do Your Legs Feel?", ["Fresh", "Normal", "Tight Calves", "Sore / Heavy"])
            notes = st.text_input("Workout Notes", value=default_notes, placeholder="e.g., 6x800m repeats or easy recovery")
            if st.form_submit_button("Save Run"):
                shoe_val = "" if selected_shoe == "None" else selected_shoe
                cur.execute(
                    "INSERT INTO runs (username, run_date, miles, minutes, notes, shoe, start_lat, start_lon, end_lat, end_lon, rpe, soreness, elev_gain_ft, surface) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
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
                    ),
                )
                conn.commit()
                safe_sync(conn)
                st.success(f"Saved {miles} mi on {run_date} to your weekly total!")
                st.rerun()

    if my_runs:
        st.divider()
        st.subheader("📊 Mileage Chart, Surface Breakdown & CSV Recruiting Export")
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
            st.markdown("**Surface Mileage Split**")
            st.dataframe(surf_summary, use_container_width=True, hide_index=True)

        export_df = df_runs[["Date", "Miles", "Minutes", "Pace", "Surface", "RPE", "Feel", "Shoe", "Notes"]]
        st.dataframe(export_df, use_container_width=True, hide_index=True)

        st.download_button(
            label="📥 Export Full Training Log (CSV for College Coaches)",
            data=export_df.to_csv(index=False).encode("utf-8"),
            file_name=f"running_rivals_log_{username}.csv",
            mime="text/csv",
        )

        with st.expander("🗑️ Delete an Accidental or Duplicate Run"):
            del_choices = {
                f"#{r[0]} — {r[1]} | {r[2]} mi in {r[3]} min ({r[4] or 'No notes'})": r[0]
                for r in my_runs
            }
            chosen_del = st.selectbox("Select run to remove", list(del_choices.keys()))
            if st.button("Delete Selected Run"):
                cur.execute("DELETE FROM runs WHERE id = ? AND username = ?", (del_choices[chosen_del], username))
                cur.execute("DELETE FROM kudos WHERE run_id = ?", (del_choices[chosen_del],))
                conn.commit()
                safe_sync(conn)
                st.success("Run removed.")
                st.rerun()


# ---------------------------------------------------------
# Page 4: Recent Crew Activity Feed & One-Tap Kudos
# ---------------------------------------------------------
with tab_feed:
    st.subheader("👊 Recent Crew & Community Runs")
    feed_scope = st.radio("Feed Filter", ["My Team Crew", "All Runners"], horizontal=True)

    if feed_scope == "My Team Crew" and user_team:
        cur.execute("""
            SELECT r.id, r.username, u.team, r.run_date, r.miles, r.minutes, r.notes, r.rpe
            FROM runs r
            JOIN users u ON r.username = u.username
            WHERE u.team = ?
            ORDER BY r.run_date DESC, r.id DESC
            LIMIT 20
        """, (user_team,))
    else:
        cur.execute("""
            SELECT r.id, r.username, u.team, r.run_date, r.miles, r.minutes, r.notes, r.rpe
            FROM runs r
            JOIN users u ON r.username = u.username
            ORDER BY r.run_date DESC, r.id DESC
            LIMIT 20
        """)
    recent_feed = cur.fetchall()

    if recent_feed:
        for r_id, r_user, r_team, r_dt, r_mi, r_min, r_note, r_rpe in recent_feed:
            cur.execute("SELECT COUNT(*) FROM kudos WHERE run_id = ?", (r_id,))
            k_count = cur.fetchone()[0]
            pace_str = format_seconds_to_pace((float(r_min) * 60.0) / max(float(r_mi), 0.01))

            fc1, fc2 = st.columns([4.2, 1])
            with fc1:
                crew_tag = f"[{r_team}]" if r_team else ""
                note_txt = f" — _{r_note}_" if r_note else ""
                st.markdown(f"**{r_user}** {crew_tag} ran **{r_mi} mi** in **{r_min} min** (`{pace_str} /mi`, RPE `{r_rpe or 5}/10`) on `{r_dt}`{note_txt}")
            with fc2:
                if st.button(f"👊 Kudos ({k_count})", key=f"kudos_{r_id}"):
                    try:
                        cur.execute("INSERT INTO kudos (run_id, giver) VALUES (?, ?)", (r_id, username))
                        conn.commit()
                        safe_sync(conn)
                        st.rerun()
                    except Exception:
                        st.toast("You already gave kudos on this run!")
    else:
        st.info("No runs logged yet. Log a run to start the activity feed!")


# ---------------------------------------------------------
# Page 5: Leaderboard, Track Relay Optimizer & XC Virtual Dual Meet
# ---------------------------------------------------------
with tab_board:
    if user_team:
        st.subheader(f"🚩 {user_team} Collective Season Challenge & Share Link")
        share_url = f"https://runningrivels.com/?crew={user_team.replace(' ', '%20')}"
        st.caption(f"Shareable Team Crew Leaderboard Link: `{share_url}`")

        cur.execute("SELECT goal_title, target_miles FROM crew_goals WHERE team = ?", (user_team,))
        cg = cur.fetchone()
        cg_title = cg[0] if cg else "1,000-Mile Summer & Season Base Challenge"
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

        with st.expander("✏️ Edit Team Crew Collective Goal"):
            with st.form("crew_goal_form"):
                new_cg_title = st.text_input("Challenge Name", value=cg_title)
                new_cg_target = st.number_input("Target Collective Miles", min_value=50.0, max_value=50000.0, value=cg_target, step=50.0)
                if st.form_submit_button("Save Crew Challenge"):
                    cur.execute(
                        "INSERT INTO crew_goals (team, goal_title, target_miles) VALUES (?, ?, ?) "
                        "ON CONFLICT(team) DO UPDATE SET goal_title = excluded.goal_title, target_miles = excluded.target_miles",
                        (user_team, new_cg_title.strip(), float(new_cg_target)),
                    )
                    conn.commit()
                    safe_sync(conn)
                    st.success("Crew challenge updated!")
                    st.rerun()
        st.divider()

    b_col, xc_col = st.columns([1.25, 1])

    with b_col:
        st.subheader("🏆 Mileage & Weekly Crown Leaderboard")
        crew_filter = st.selectbox("Filter by Team Crew", ["All Runners", "My Team Crew Only"])

        if crew_filter == "My Team Crew Only" and user_team:
            cur.execute("SELECT username, team FROM users WHERE team = ?", (user_team,))
        else:
            cur.execute("SELECT username, team FROM users")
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
            display_name = f"👑 {u_name}" if (u_name == crew_weekly_leader and u_tm == user_team) else u_name
            board_rows.append({
                "Runner": display_name,
                "Team Crew": u_tm or "Independent",
                "This Week": u_wk_miles,
                "Streak": f"{u_streak}d",
                "Total Miles": u_miles,
            })

        df_board = pd.DataFrame(board_rows).sort_values(by=["Total Miles"], ascending=False)
        st.dataframe(df_board, use_container_width=True, hide_index=True)

    with xc_col:
        st.subheader("🎽 XC 5-Runner Virtual Dual Meet")
        st.caption("Compares top 5 runners per Team Crew using official 5K PR displacement scoring (lowest score wins).")
        cur.execute("SELECT DISTINCT team FROM users WHERE team != ''")
        teams_list = [t[0] for t in cur.fetchall()]

        if len(teams_list) >= 2:
            t1 = st.selectbox("Home Team Crew", teams_list, index=0)
            t2 = st.selectbox("Visiting Team Crew", teams_list, index=1)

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
                    meet_rows.append({"Place": f"#{place}", "Runner": rn, "Crew": tm, "5K PR": p5_str})

                s1_col, s2_col = st.columns(2)
                s1_col.metric(f"{t1} Score", f"{score_1} pts")
                s2_col.metric(f"{t2} Score", f"{score_2} pts")
                st.dataframe(pd.DataFrame(meet_rows), use_container_width=True, hide_index=True)
            else:
                st.info("Both crews need at least one runner with a saved 5K PR in **Shoes, PRs & Recruiting**.")
        else:
            st.info("Once two different Team Crews join and enter 5K PRs, run a live cross country dual meet here!")

    st.divider()
    st.subheader("🏃‍♂️ Track Relay Team Lineup Optimizer (4×100m, 4×400m & 4×800m)")
    relay_ev = st.radio("Select Relay Event", ["4×100m Relay", "4×400m Relay", "4×800m Relay"], horizontal=True)
    rc1, rc2, rc3, rc4 = st.columns(4)
    default_splits = ["11.40", "11.55", "11.65", "11.30"] if "100" in relay_ev else (["52.5", "53.4", "54.0", "51.8"] if "400" in relay_ev else ["2:02.0", "2:05.5", "2:06.0", "2:00.5"])
    leg_inputs = []
    for idx, col_obj in enumerate([rc1, rc2, rc3, rc4], start=1):
        with col_obj:
            r_nm = st.text_input(f"Runner {idx} Name", value=f"Runner {idx}", key=f"rel_nm_{idx}")
            r_sp = st.text_input(f"Leg {idx} Split", value=default_splits[idx - 1], key=f"rel_sp_{idx}")
            s_val = parse_time_to_seconds(r_sp)
            if s_val:
                leg_inputs.append((r_nm, s_val, r_sp))

    if len(leg_inputs) == 4:
        sorted_legs = sorted(leg_inputs, key=lambda x: x[1])
        optimal_order = [sorted_legs[1], sorted_legs[2], sorted_legs[3], sorted_legs[0]]
        total_relay_sec = sum(x[1] for x in optimal_order)
        st.success(
            f"⏱️ **Projected {relay_ev} Time:** **`{format_seconds_to_pace(total_relay_sec, True)}`**  |  "
            f"**Optimal Order:** 1. {optimal_order[0][0]} (`{optimal_order[0][2]}`) → "
            f"2. {optimal_order[1][0]} (`{optimal_order[1][2]}`) → "
            f"3. {optimal_order[2][0]} (`{optimal_order[2][2]}`) → "
            f"4. Anchor: **{optimal_order[3][0]}** (`{optimal_order[3][2]}`)"
        )


# ---------------------------------------------------------
# Page 6: Running Shoe Tracker, PR Trophy Case, NCAA Recruiting & Taper
# ---------------------------------------------------------
with tab_gear:
    g_left, g_right = st.columns(2)

    with g_left:
        st.subheader("🥇 Personal Records, Goal Race & Taper")
        default_race_dt = get_local_today() + timedelta(days=21)
        if goal_race_date:
            try:
                default_race_dt = parse_run_date_safe(goal_race_date)
            except Exception:
                pass

        with st.form("pr_form"):
            t_in = st.text_input("Team / School Crew", value=user_team)
            wg_in = st.number_input("Weekly Mileage Goal (miles)", min_value=1.0, max_value=200.0, value=weekly_goal, step=1.0)
            gr_name = st.text_input("Target Championship Meet (optional)", value=goal_race_name, placeholder="e.g., League Finals or CIF Prelims")
            gr_date = st.date_input("Target Meet Date", value=default_race_dt)
            p100 = st.text_input("100m Dash PR (seconds)", value=pr_100, placeholder="e.g., 11.45")
            p400 = st.text_input("400m Dash PR", value=pr_400, placeholder="e.g., 52.8 or 0:52.8")
            p16 = st.text_input("1600m PR", value=pr_1600, placeholder="e.g., 4:38")
            p32 = st.text_input("3200m PR", value=pr_3200, placeholder="e.g., 10:05")
            p5k = st.text_input("5K XC PR", value=pr_5k, placeholder="e.g., 16:42")
            if st.form_submit_button("Save Profile, PRs & Taper Plan"):
                cur.execute(
                    "UPDATE users SET team = ?, weekly_goal = ?, goal_race_name = ?, goal_race_date = ?, "
                    "pr_100 = ?, pr_400 = ?, pr_1600 = ?, pr_3200 = ?, pr_5k = ? WHERE username = ?",
                    (t_in.strip(), float(wg_in), gr_name.strip(), str(gr_date), p100.strip(), p400.strip(), p16.strip(), p32.strip(), p5k.strip(), username),
                )
                conn.commit()
                safe_sync(conn)
                st.success("Profile, PRs, and Taper Plan updated!")
                st.rerun()

        pr_story = generate_story_card_png(
            "PR TROPHY CASE",
            f"{username} • {user_team or 'Running Rivals'}",
            [
                ("100m / 400m PRs", f"{pr_100 or '—'}  |  {pr_400 or '—'}"),
                ("1600m / 3200m PRs", f"{pr_1600 or '—'}  |  {pr_3200 or '—'}"),
                ("5K Cross Country PR", pr_5k or "Not set"),
                ("Active Running Streak", f"{streak_days} Days ({total_miles} Lifetime Miles)"),
            ],
        )
        if pr_story:
            st.download_button(
                label="📸 Download PR Trophy Story Card (PNG)",
                data=pr_story,
                file_name=f"running_rivals_prs_{username}.png",
                mime="image/png",
            )

    with g_right:
        st.subheader("🎓 College Recruiting Standards Checker (NCAA D1/D2/D3/NAIA)")
        rec_gender = st.radio("Division Category", ["Boys / Men", "Girls / Women"], horizontal=True)
        user_marks_map = {
            "100m": pr_100,
            "400m": pr_400,
            "1600m (1 Mile)": pr_1600,
            "3200m (2 Mile)": pr_3200,
            "5K Cross Country": pr_5k,
        }
        rec_rows = []
        for ev_k, stds in RECRUITING_STANDARDS[rec_gender].items():
            u_sec = parse_time_to_seconds(user_marks_map[ev_k])
            if not u_sec:
                status = "Enter PR to check"
            elif u_sec <= stds["NCAA D1 Scholarship"]:
                status = "🔥 NCAA D1 Scholarship Qualifier!"
            elif u_sec <= stds["NCAA D1 Walk-On / D2"]:
                status = "✅ NCAA D1 Walk-On / D2 Standard"
            elif u_sec <= stds["NCAA D3 / NAIA"]:
                status = "🏅 NCAA D3 / NAIA Recruit Standard"
            else:
                gap_d3 = round(u_sec - stds["NCAA D3 / NAIA"], 1)
                status = f"{gap_d3}s away from D3 / NAIA"
            rec_rows.append({
                "Event": ev_k,
                "Your PR": user_marks_map[ev_k] or "—",
                "D1 Walk-On / D2": format_seconds_to_pace(stds["NCAA D1 Walk-On / D2"], True),
                "D3 / NAIA": format_seconds_to_pace(stds["NCAA D3 / NAIA"], True),
                "Recruiting Status": status,
            })
        st.dataframe(pd.DataFrame(rec_rows), use_container_width=True, hide_index=True)

        st.divider()
        st.subheader("👟 Running Shoe Mileage Tracker (400-Mi Alert)")
        with st.form("add_shoe_form"):
            s_name = st.text_input("Add New Shoe Pair", placeholder="e.g., Nike Pegasus 41 or Hoka Mach 6")
            s_init = st.number_input("Starting Miles Already on Shoe", min_value=0.0, max_value=1000.0, value=0.0, step=5.0)
            if st.form_submit_button("Add Shoe"):
                if s_name.strip():
                    cur.execute(
                        "INSERT INTO shoes (username, shoe_name, initial_miles) VALUES (?, ?, ?)",
                        (username, s_name.strip(), float(s_init)),
                    )
                    conn.commit()
                    safe_sync(conn)
                    st.success(f"Added {s_name.strip()}!")
                    st.rerun()

        if my_shoes:
            for s_id, s_nm, s_ini in my_shoes:
                logged_on_shoe = sum(float(r[2]) for r in my_runs if r[5] == s_nm)
                total_shoe_mi = round(float(s_ini) + logged_on_shoe, 1)
                status_tag = (
                    "⚠️ Replace Now (400+ mi)" if total_shoe_mi >= 400.0
                    else ("🟡 Midsole Wearing (300+ mi)" if total_shoe_mi >= 300.0 else "✅ Healthy Cushion")
                )
                st.write(f"**{s_nm}** — `{total_shoe_mi} / 400 mi` ({status_tag})")
                st.progress(min(total_shoe_mi / 400.0, 1.0))
        else:
            st.info("Add your daily trainers above, then pick them when logging a run to track shoe wear.")


# ---------------------------------------------------------
# Page 7: Positive/Negative Splits, VDOT, AI Coach Plan, Altitude/Wind & Timer
# ---------------------------------------------------------
with tab_calc:
    render_splits_and_vdot_tools(
        default_5k_pr=pr_5k if pr_5k else "18:30",
        target_weekly_miles=weekly_goal,
    )
